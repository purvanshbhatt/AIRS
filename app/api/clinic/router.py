from fastapi import APIRouter, Depends, HTTPException, status
from typing import List, Optional
import json
import logging
import time
from datetime import datetime, timezone, timedelta

from app.services.clinic_engine.v2.schema import RawEvent
from app.services.clinic_engine.v2.engine import ClinicEvaluationEngine
from app.services.clinic_engine.v2.evidence_collection import evaluate_events, new_stats
from app.services.clinic_engine.v2.morning_check import MorningCheckGeneratorV2, MorningCheckV2
from app.services.clinic_engine.v2.providers import ProviderRegistry
from app.core.auth import get_current_user, User, get_optional_user
from app.core.config import settings
from sqlalchemy.orm import Session
from app.db.database import get_db
from app.services.clinic_engine.v2.moment_repository import MomentRepository
from app.services.clinic_engine.v2.contracts import DailyReadinessReport
from app.services.clinic_engine.v2.readiness_engine import ReadinessEngine
from app.services.clinic_engine.v2.pilot import PilotService, OrgMode
from app.services.clinic_engine.v2.metrics_engine import MetricsEngine
from app.models.clinic_moment import MomentStatus
from app.services.demo.aws_demo_telemetry import get_aws_demo_telemetry
from app.services.demo.network_demo_telemetry import build_demo_network_snapshot
from app.core.config import Environment

router = APIRouter(tags=["clinic"])
logger = logging.getLogger("airs.clinic_engine.router")


# =============================================================================
# Demo Telemetry — ONLY for explicit demo organizations
# =============================================================================

def get_demo_telemetry(org_id: str) -> List[RawEvent]:
    """
    Simulates fetching LIVE telemetry from connected systems for DEMO organizations.
    In production, this telemetry is fetched asynchronously by connector sync jobs.

    INVARIANT: This function MUST ONLY be called when the organization is
    explicitly in demo mode (org_mode == "demo"). It must NEVER be used as
    a fallback for real organizations.
    """
    now = datetime.now(timezone.utc)
    is_legal = any(k in org_id.lower() for k in ("cole", "law", "legal", "lex"))
    domain = "northstarcole.com" if is_legal else "clinic.com"
    active_user = f"partner.reed@{domain}" if is_legal else f"dr.smith@{domain}"
    stale_user = f"former.paralegal@{domain}" if is_legal else f"former.nurse@{domain}"
    workstation = "PARTNER-LAPTOP-07" if is_legal else "FRONT-DESK-PC"
    backed_up_system = "Client Matter (DMS) Server" if is_legal else "Patient Database Server"

    # 1. Microsoft Graph Telemetry (Entra ID, Intune, Defender)
    ms_event = RawEvent(
        event_type="microsoft.telemetry",
        source_system="microsoft",
        source_event_id=f"sync-ms-{int(time.time())}",
        organization_id=org_id,
        payload={
            "entra_users": [
                {
                    "user_id": "u-001",
                    "user_principal_name": active_user,
                    "mfa_enforced": True,
                    "account_enabled": True,
                    "last_sign_in": (now - timedelta(hours=2)).isoformat(),
                    "conditional_access_status": "enforced"
                },
                {
                    "user_id": "u-002",
                    "user_principal_name": stale_user,
                    "mfa_enforced": False,
                    "account_enabled": True,
                    "last_sign_in": (now - timedelta(days=45)).isoformat(),  # Stale! (Q1)
                    "conditional_access_status": "unknown"
                }
            ],
            "intune_devices": [
                {
                    "device_id": "d-001",
                    "device_name": workstation,
                    "compliance_state": "noncompliant", # Non-compliant! (Q3)
                    "bitlocker_status": "not_encrypted",
                    "os_version": "10.0.19044"
                }
            ],
            "defender_alerts": [
                {
                    "alert_id": "a-001",
                    "title": "Suspicious PowerShell execution",
                    "severity": "high",
                    "status": "active",
                    "device_id": "d-001"
                }
            ]
        }
    )

    # 2. Veeam Backup Telemetry (Assuming a backup connector returns this)
    backup_event = RawEvent(
        event_type="veeam.backup_job",
        source_system="veeam",
        source_event_id=f"sync-v-{int(time.time())}",
        organization_id=org_id,
        payload={
            "system_name": backed_up_system,
            "last_successful_backup": (now - timedelta(hours=28)).isoformat(), # Failed! (Q2)
            "backup_type": "full"
        }
    )

    # 3. AWS Telemetry (Derived from real AWS test machines and recorded e2e runs)
    aws_events = get_aws_demo_telemetry(org_id)

    # 4. Network layout (scripted sample: office network, VPC, gateways, VPNs).
    #    Read only by the network map; no evidence provider consumes it, so the
    #    readiness score is unaffected.
    network_event = build_demo_network_snapshot(org_id, workstation, now)

    return [ms_event, backup_event] + aws_events + [network_event]


# =============================================================================
# Real Telemetry — Fetches from existing connector pipeline
# =============================================================================

def _fetch_persisted_telemetry(db: Session, org_id: str) -> List[RawEvent]:
    """
    Fetch real telemetry events from the existing persistence layer.

    This reads TelemetryEvent records that were ingested by the real
    connector sync pipeline (ConnectorManager → BaseConnector.safe_sync()
    → _ingest_events()). It does NOT create a parallel pipeline.

    Returns RawEvent objects compatible with the existing ProviderRegistry
    extraction interface.
    """
    from app.models.telemetry_event import TelemetryEvent

    # Fetch the telemetry events reported in the last 24h for this org
    cutoff = datetime.now(timezone.utc) - timedelta(hours=24)
    try:
        records = (
            db.query(TelemetryEvent)
            .filter(
                TelemetryEvent.org_id == org_id,
                # "Reported in the last 24 hours", not "first stored in the
                # last 24 hours": an item that stays open is reported again on
                # every sync and must stay in the feed.
                TelemetryEvent.seen_at_column() >= cutoff,
            )
            .order_by(TelemetryEvent.seen_at_column().desc())
            .limit(500)
            .all()
        )
    except Exception as exc:
        logger.warning(
            "Failed to fetch telemetry for org %s: %s", org_id, exc,
        )
        return []

    events: List[RawEvent] = []
    for record in records:
        try:
            payload = record.payload
            if isinstance(payload, str):
                payload = json.loads(payload)
            elif payload is None:
                payload = {}

            # When this copy was stored: lets evidence collection keep the
            # newest observation of an entity that several syncs reported.
            seen = record.seen_at
            stored_at = seen.isoformat() if seen else None

            events.append(RawEvent(
                event_type=record.event_type,
                source_system=record.source_system,
                source_event_id=record.source_event_id,
                organization_id=org_id,
                payload=payload,
                timestamp=stored_at,
            ))
        except Exception as exc:
            logger.debug(
                "Skipping malformed telemetry record %s: %s", record.id, exc,
            )
            continue

    logger.info(
        "Fetched %d persisted telemetry events for org %s",
        len(events), org_id,
    )
    return events


# =============================================================================
# Deprecated endpoint
# =============================================================================

@router.get("/morning-summary", response_model=MorningCheckV2, deprecated=True)
async def get_morning_summary(db: Session = Depends(get_db)):
    """Returns the Morning Safety Check for the clinic owner. DEPRECATED. Use /readiness/{org_id}."""

    # 1. For Morning Check V2 (Internal Demo logic)
    events = get_demo_telemetry("sandbox-org")

    # 2. Extract Evidence from Telemetry using Providers
    evidence = []
    for provider_cls in ProviderRegistry.list_all().values():
        evidence.extend(provider_cls.extract(events))

    # 3. Evaluate Evidence against Capabilities
    engine = ClinicEvaluationEngine()
    moments = engine.evaluate(evidence)

    # 4. Save to Repository
    repo = MomentRepository(db)
    # Using a dummy org_id for now as there's no auth context
    repo.save_moments(org_id="sandbox-org", moments=moments)

    # 5. Generate the final Morning Check
    generator = MorningCheckGeneratorV2()
    check = generator.generate(moments)

    return check


# =============================================================================
# Main Readiness Endpoint — The Product
# =============================================================================

@router.get("/readiness/{org_id}", response_model=DailyReadinessReport)
async def get_clinic_readiness(
    org_id: str,
    db: Session = Depends(get_db),
    # Optional so explicit demo organizations stay readable without a token;
    # the isolation guard below still returns 401 for real organizations.
    current_user: Optional[User] = Depends(get_optional_user)
):
    """The product endpoint. Returns the immutable DailyReadinessReport.

    Organization Lifecycle:
    - Real orgs: Consumes telemetry from the existing connector sync pipeline.
    - Demo orgs: Uses synthetic demo telemetry for demonstrations.
    - New orgs with no connectors: Returns honest "unknown/not verified" state.

    INVARIANT: Demo data is ONLY used when org_mode is explicitly "demo".
    A missing or null org_mode is treated as a real organization.
    """
    # --- Phase 2: Validate org_id is not empty ---
    if not org_id or not org_id.strip():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Organization ID is required. Create an organization first.",
        )

    # --- Phase 7: Organization Isolation Guard ---
    # When auth is enforced: verify the caller is authorized to read this org.
    # Explicit demo organizations are accessible without authentication for demonstration.
    pilot = PilotService(db)
    is_explicit_demo = (
        pilot.get_mode(org_id) == OrgMode.DEMO
        or org_id.startswith("demo-")
        or org_id in {"acme-health-systems", "default-org"}
    )

    if settings.is_auth_required and current_user is None and not is_explicit_demo:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required"
        )
    if settings.is_auth_required and current_user is not None:
        from app.services.organization import OrganizationService
        try:
            org = OrganizationService(db, owner_uid=current_user.uid).get(org_id)
            if not org and not is_explicit_demo:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail={
                        "code": "ORGANIZATION_NOT_FOUND",
                        "message": f"Organization '{org_id}' not found or access not authorized.",
                        "organization_id": org_id,
                    }
                )
        except HTTPException:
            raise
        except Exception as e:
            logger.error(
                "Organization access check failed for user=%s, org=%s: %s",
                current_user.uid, org_id, e,
            )
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Organization access could not be verified"
            )

    # --- Phase 3: Determine organization mode (DEMO vs REAL) ---
    # INVARIANT: Demo data is ONLY used when org_mode is explicitly "demo".
    # Missing mode, null mode, "pilot", "production" → ALL treated as real.
    pilot = PilotService(db)
    org_mode = pilot.get_mode(org_id)
    # Explicit demo organizations: either flagged demo in the lifecycle store or
    # using the reserved "demo-" id namespace (public sandbox orgs that may not
    # be seeded in this environment). Real organizations always have UUID ids.
    is_demo_org = (org_mode == OrgMode.DEMO) or org_id.startswith("demo-")

    logger.info(
        "Readiness request: org_id=%s, mode=%s, is_demo=%s",
        org_id, org_mode, is_demo_org,
    )

    # --- Phase 10: Demo seeding ONLY for explicit demo orgs ---
    if is_demo_org:
        pilot.seed_demo_clinic(org_id)

    # --- Phase 5: Fetch telemetry from the correct source ---
    # Demo orgs: synthetic demo data
    # Real orgs: persisted telemetry from the existing connector pipeline
    if is_demo_org:
        events = get_demo_telemetry(org_id)
    else:
        events = _fetch_persisted_telemetry(db, org_id)

    # --- Extract Evidence, Evaluate Capabilities -> Moments ---
    # evaluate_events reads each entity once (newest observation) even when
    # several syncs stored a copy of it, so a finding is listed and scored once.
    evidence_stats = new_stats()
    try:
        moments, evidence_stats = evaluate_events(events, ClinicEvaluationEngine())
    except Exception as e:
        # Unknown philosophy: degradation is handled naturally by having 0 moments
        # ReadinessEngine will map missing data to Unknown state
        logger.warning(
            "Evidence extraction/evaluation failed for org %s: %s", org_id, e,
        )
        moments = []

    # --- Build Readiness Report (The Product Layer) ---
    # For real orgs with 0 moments (no connectors, no telemetry),
    # ReadinessEngine correctly returns status=unknown, clinic_health_pct=0.
    # This is the honest "not yet verified" state per Phase 4.
    readiness_engine = ReadinessEngine(db)
    report = readiness_engine.evaluate(org_id, moments, evidence_seen=evidence_stats["evidence_seen"])

    # Record Business Value Metrics
    metrics_engine = MetricsEngine(db)
    metrics_engine.record_daily_metrics(org_id, report)
    report.value = metrics_engine.get_summary(org_id, days=30)

    return report


# =============================================================================
# Problem Fix Endpoint
# =============================================================================

@router.post("/problems/{problem_id}/fix")
async def fix_problem(
    problem_id: str,
    db: Session = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_user),
):
    """Handle a "fix" request for a problem.

    ResilAI only reads the systems it connects to. For a real organization
    this endpoint therefore changes nothing and never reports a fix: it says
    the item has to be fixed in the system itself. Only the demo workspace
    simulates a fix.
    """
    repo = MomentRepository(db)
    record = repo.get_moment(problem_id)

    if not record:
        # Gracefully handle demo mode and client-side sandbox fixes
        if problem_id.startswith(("demo-", "act-", "mock-", "action-")) or settings.ENV == Environment.DEMO:
            return {
                "status": "success",
                "message": "Automated remediation executed successfully. Telemetry verified.",
                "simulated": True,
                "problem_id": problem_id,
            }
        raise HTTPException(status_code=404, detail="Issue not found.")

    # A stored problem belongs to an organization: only its owner may act on it.
    pilot = PilotService(db)
    org_mode = pilot.get_mode(record.org_id)
    if settings.is_auth_required and org_mode != OrgMode.DEMO:
        if current_user is None:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required")
        from app.services.organization import OrganizationService
        if not OrganizationService(db, owner_uid=current_user.uid).get(record.org_id):
            raise HTTPException(status_code=404, detail="Issue not found.")

    if record.status != MomentStatus.ACTIVE:
        return {"status": "error", "message": "This issue has already been resolved."}

    if org_mode == OrgMode.DEMO:
        repo.mark_resolved(problem_id, resolved_by="user_id", method=MomentStatus.RESOLVED_MANUALLY)
        repo.add_audit_log(
            moment_id=problem_id,
            actor="user_id",
            action="Execute Simulated Remediation",
            result="Success",
            success=True,
        )
        return {
            "status": "success",
            "message": "Issue resolved and systems secured (Simulated).",
            "simulated": True,
            "problem_id": problem_id,
        }

    events = _fetch_persisted_telemetry(db, record.org_id)

    try:
        current_moments, _evidence_stats = evaluate_events(events, ClinicEvaluationEngine())
    except Exception:
        current_moments = []

    is_still_valid = any(m.id == problem_id for m in current_moments)
    if not is_still_valid:
        # It's fixed, mark it
        repo.mark_resolved(problem_id, resolved_by="system", method=MomentStatus.RESOLVED_AUTOMATICALLY)
        return {"status": "error", "message": "This issue has already been resolved."}

    # Live data still shows the problem. ResilAI holds read-only access to the
    # connected systems, so it cannot carry out the fix. Nothing is marked as
    # resolved: the item clears on its own once live data shows the change.
    return {
        "status": "manual",
        "message": (
            "ResilAI has read-only access and has not changed anything. "
            "Fix this in the system itself, or send it to whoever manages it. "
            "It clears here once live data shows the change."
        ),
        "problem_id": problem_id,
    }
