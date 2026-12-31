import uuid
from datetime import datetime, timezone
from typing import Dict, List, Optional

from sqlalchemy.orm import Session

from app.services.clinic_engine.v2.contracts import (
    DailyReadinessReport,
    ReadinessStatus,
    TimelineEvent,
    ReadinessCheck,
    UnknownItem,
    ActionCard,
    VerificationContext,
    ClinicContext,
    OperationalReadiness,
    BusinessContinuity,
    ConnectorReadiness,
    VerificationExplanation,
)
from app.services.clinic_engine.v2.schema import ClinicMoment, EvidenceKind, Verdict
from app.services.clinic_engine.v2.risk_engine import BusinessRiskEngine
from app.services.clinic_engine.v2.action_engine import ActionEngine
from app.services.clinic_engine.v2.trust_engine import TrustEngine
from app.services.clinic_engine.v2.coverage_engine import CoverageEngine
from app.services.clinic_engine.v2.explainability_engine import ExplainabilityEngine

COVERAGE_LABELS = {
    EvidenceKind.USER_ACCOUNT_STATUS.value: "User accounts",
    EvidenceKind.DEVICE_SECURITY_STATUS.value: "Devices",
    EvidenceKind.BACKUP_STATUS.value: "Backup jobs",
    EvidenceKind.SECURITY_ALERT.value: "Security alerts",
    EvidenceKind.VULNERABILITY_SCAN.value: "Vulnerabilities",
}


class ReadinessEngine:
    """The product layer aggregator.
    
    Converts raw capabilities and evidence into the DailyReadinessReport contract.
    This is what answers: 'Can this clinic safely open today?'
    """

    def __init__(self, db: Session):
        self.db = db
        self.risk_engine = BusinessRiskEngine(db)
        self.action_engine = ActionEngine()
        self.trust_engine = TrustEngine(db)
        self.coverage_engine = CoverageEngine(db)
        self.explainability_engine = ExplainabilityEngine()

    def evaluate(self, org_id: str, moments: List[ClinicMoment],
                 evidence_seen: Optional[Dict[str, List[str]]] = None) -> DailyReadinessReport:
        """The main product method. Produces the morning readiness check.

        ``evidence_seen`` holds the kinds of evidence each connector delivered.
        A connector covers only those, and without a backup job that reported a
        result, whether the organization can recover is not known.
        """
        evidence_seen = evidence_seen or {}
        # 1. Build clinic context (Layer 1)
        context = self.risk_engine.build_clinic_context(org_id)
        
        # 2. Assess business risk for each moment (Layer 2)
        assessments = {}
        for m in moments:
            assessments[m.id] = self.risk_engine.assess_moment(m, context)
            
        # 3. Build action cards (Layer 3)
        actions = {}
        for m in moments:
            actions[m.id] = self.action_engine.build_action_cards(m, assessments[m.id], context)
            
        # 4. Build verification contexts (Layer 4)
        verifications = {}
        for m in moments:
            verifications[m.id] = self.trust_engine.build_verification_context(m, org_id)
            
        # 5. Coverage and Connectors
        coverage = self.coverage_engine.assess_coverage(org_id)
        # Note: TrustEngine could also expose connector health, or CoverageEngine
        # For this prototype, we'll build a simplified view
        
        # 6. Build Checks (pass, fail, warning, unknown)
        passed_checks = []
        failed_checks = []
        warnings = []
        unknowns = []
        immediate_actions = []
        
        for m in moments:
            status = "pass"
            if m.verdict == Verdict.CRITICAL:
                status = "fail"
            elif m.verdict == Verdict.CONCERN:
                status = "warning"
            elif m.verdict == Verdict.UNKNOWN:
                status = "unknown"
                
            verification = verifications.get(m.id)
            moment_actions = actions.get(m.id, [])
            explanation = self.explainability_engine.build_explanation(
                moment=m,
                verdict_status=status,
                verification=verification,
                actions=moment_actions
            )
                
            check = ReadinessCheck(
                check_id=m.id,
                label=m.translation.what_happened,
                status=status,
                detail=m.translation.why_care,
                verification=verification,
                action=moment_actions[0] if moment_actions else None,
                explanation=explanation
            )
            
            if status == "pass":
                passed_checks.append(check)
            elif status == "fail":
                failed_checks.append(check)
                immediate_actions.extend(moment_actions)
            elif status == "warning":
                warnings.append(check)
            elif status == "unknown":
                unknowns.append(
                    UnknownItem(
                        label=m.translation.what_happened,
                        impact="Confidence reduced due to missing data.",
                        source=verification.verification_source if verification else "Unknown",
                    )
                )

        overall_verification = self.trust_engine.build_overall_verification(org_id)

        # 7. Determine Overall Status
        if failed_checks:
            overall_status = ReadinessStatus.critical_risk
        elif warnings:
            overall_status = ReadinessStatus.action_needed
        elif unknowns or overall_verification.confidence_pct < 100:
            overall_status = ReadinessStatus.unknown
        else:
            overall_status = ReadinessStatus.safe_to_open

        # 8. Calculate Business Health (0-100)
        # INVARIANT: Absence of evidence must never become evidence of readiness.
        # When confidence is 0 (no connectors, no evidence), health MUST be 0.
        # When status is unknown, health is capped at the verification confidence level.
        if overall_verification.confidence_pct == 0:
            # No evidence at all — cannot assert any health score
            clinic_health_pct = 0
        else:
            clinic_health_pct = 100
            clinic_health_pct -= len(failed_checks) * 15
            clinic_health_pct -= len(warnings) * 5
            clinic_health_pct -= len(unknowns) * 2
            clinic_health_pct = max(0, clinic_health_pct)
            # Cap at verification confidence to prevent overstating health
            # when evidence coverage is partial
            if overall_status == ReadinessStatus.unknown:
                clinic_health_pct = min(clinic_health_pct, overall_verification.confidence_pct)

        # 9. Generate Greeting and Summary
        greeting = f"Good Morning {context.primary_contact}" if context.primary_contact else "Good Morning"
        
        if overall_status == ReadinessStatus.safe_to_open:
            summary = "Your clinic is ready. We checked your systems overnight and found no issues."
        elif overall_status == ReadinessStatus.action_needed:
            summary = f"Your clinic has {len(warnings)} item(s) that need attention."
        elif overall_status == ReadinessStatus.critical_risk:
            summary = f"Your clinic has {len(failed_checks)} critical risk(s) preventing safe operation."
        else:
            summary = "We cannot fully determine your clinic's readiness due to missing data or offline systems."

        # 9a. Business Continuity Logic
        max_downtime = 0
        critical_systems_affected = []
        for check in failed_checks:
            # Re-map check back to moment for assessment
            for m in moments:
                if m.translation.what_happened == check.label:
                    if assessments[m.id].downtime_hours > max_downtime:
                        max_downtime = assessments[m.id].downtime_hours
                    
                    # Try to extract system from moment context or assume from capability
                    if "backup" in m.capability_id.lower() and "Backup Server" not in critical_systems_affected:
                        critical_systems_affected.append("Backup Server")
                    if "network" in m.capability_id.lower() and "Network Firewall" not in critical_systems_affected:
                        critical_systems_affected.append("Network Firewall")
                    break

        can_operate = overall_status == ReadinessStatus.safe_to_open
        if any("backup" in c.label.lower() for c in failed_checks):
            can_recover = False
        else:
            backup_seen = any(EvidenceKind.BACKUP_STATUS.value in kinds for kinds in evidence_seen.values())
            can_recover = True if backup_seen else None

        # Ensure deterministic ordering for frontend arrays
        failed_checks.sort(key=lambda x: x.label)
        passed_checks.sort(key=lambda x: x.label)
        warnings.sort(key=lambda x: x.label)
        unknowns.sort(key=lambda x: x.label)
        immediate_actions.sort(key=lambda x: x.action_id)
        critical_systems_affected.sort()
        
        # Determine operational readiness
        current_blockers = [c.label for c in failed_checks]
        
        operational_readiness = OperationalReadiness(
            can_operate_today=can_operate,
            can_recover=can_recover,
            current_blockers=current_blockers,
            estimated_downtime_minutes=int(max_downtime * 60),
            # No connector reports on a named critical system, so none is verified.
            critical_systems_verified=[],
            critical_systems_assumed=sorted(s.system_name for s in context.critical_systems),
        )
        business_continuity = BusinessContinuity(operational_readiness=operational_readiness)
        
        # 9b. Connectors Readiness dynamically
        # Let's load the connectors for the org_id to build the connector readiness
        from app.models.connector import Connector, ConnectorStatus
        failed_connectors = 0
        try:
            # Includes a connector that is mid-sync and has synced before.
            from app.services.clinic_engine.v2.coverage_engine import connected_connectors
            connector_models = connected_connectors(self.db, org_id)
            failed_connectors = self.db.query(Connector).filter(
                Connector.org_id == org_id, Connector.status == ConnectorStatus.error
            ).count()
        except Exception:
            connector_models = []
        
        connectors_readiness = []
        for c in connector_models:
            from app.services.clinic_engine.v2.trust_engine import SOURCE_DISPLAY_NAMES
            conn_name = SOURCE_DISPLAY_NAMES.get(c.connector_type.value if hasattr(c.connector_type, 'value') else c.connector_type, str(c.connector_type))
            
            # Simple humanize for last sync
            last_sync_desc = "Unknown"
            if c.last_sync_at:
                seconds = (datetime.now(timezone.utc) - c.last_sync_at.replace(tzinfo=timezone.utc)).total_seconds()
                if seconds < 3600:
                    last_sync_desc = f"{int(seconds/60)} minutes ago"
                else:
                    last_sync_desc = f"{int(seconds/3600)} hours ago"

            # The AWS connector is registered under either name; its evidence uses one.
            source = "aws_security_hub" if c.connector_type == "aws" else c.connector_type
            kinds = evidence_seen.get(source, [])

            connectors_readiness.append(ConnectorReadiness(
                name=conn_name,
                connected=True,
                last_verified_at=c.last_sync_at,
                status=c.health_status or "unknown",
                coverage=[label for kind, label in COVERAGE_LABELS.items() if kind in kinds],
                confidence_pct=self.trust_engine.connector_confidence(c)
            ))

        healthy = sum(c.status == "healthy" for c in connectors_readiness)
        connector_health_pct = 100 * healthy // ((len(connectors_readiness) + failed_connectors) or 1)

        # 9b. Timeline: what was checked overnight, in plain words, chronological.
        # Built from the evaluated checks (timestamped by the moment that
        # produced them) and connector sync times. Never fabricated.
        timeline: List[TimelineEvent] = []
        moment_by_label = {}
        for m in moments:
            try:
                moment_by_label[m.translation.headline] = m
            except Exception:
                continue
        def _ts_for(check):
            m = moment_by_label.get(check.label)
            return getattr(m, "generated_at", None) or datetime.now(timezone.utc)
        def _source_for(check):
            v = getattr(check, "verification", None)
            src = getattr(v, "source", None) or getattr(v, "connector_name", None) if v else None
            return src or "ResilAI checks"
        for check in failed_checks:
            timeline.append(TimelineEvent(timestamp=_ts_for(check), icon="error", label=check.label,
                                          detail=check.detail, source=_source_for(check)))
        for check in warnings:
            timeline.append(TimelineEvent(timestamp=_ts_for(check), icon="warning", label=check.label,
                                          detail=check.detail, source=_source_for(check)))
        for check in passed_checks:
            timeline.append(TimelineEvent(timestamp=_ts_for(check), icon="check", label=check.label,
                                          detail=check.detail, source=_source_for(check)))
        for c in connectors_readiness:
            if c.last_verified_at:
                timeline.append(TimelineEvent(timestamp=c.last_verified_at, icon="info",
                                              label=f"{c.name} sent fresh data",
                                              detail=f"Covers: {', '.join(c.coverage)}" if c.coverage else None,
                                              source=c.name))
        # One entry per distinct label (repeated findings collapse into a count).
        seen = {}
        deduped: List[TimelineEvent] = []
        for e in timeline:
            key = (e.icon, e.label)
            if key in seen:
                seen[key] += 1
                continue
            seen[key] = 1
            deduped.append(e)
        for e in deduped:
            n = seen[(e.icon, e.label)]
            if n > 1:
                e.detail = f"{e.detail + ' ' if e.detail else ''}({n} occurrences)"
        deduped.sort(key=lambda e: e.timestamp.timestamp() if e.timestamp else 0, reverse=True)
        timeline = deduped[:40]

        # 10. Assemble Product Contract
        report = DailyReadinessReport(
            report_id=str(uuid.uuid4()),
            org_id=org_id,
            report_date=datetime.now(timezone.utc).strftime("%Y-%m-%d"),
            generated_at=datetime.now(timezone.utc),
            status=overall_status,
            clinic_health_pct=clinic_health_pct,
            connector_health_pct=connector_health_pct,
            greeting=greeting,
            summary=summary,
            timeline=timeline,
            business_continuity=business_continuity,
            passed_checks=passed_checks,
            failed_checks=failed_checks,
            warnings=warnings,
            unknowns=unknowns,
            immediate_actions=immediate_actions,
            coverage=self.coverage_engine.assess_coverage(org_id),
            connectors=connectors_readiness,
            verification=overall_verification,
            audit_snapshot_id=str(uuid.uuid4()),
            checks_performed=len(moments),
            devices_checked=len(context.devices),
            accounts_checked=len(context.staff),
            backups_verified=len([s for s in context.critical_systems if s.backup_required])
        )
        return report
