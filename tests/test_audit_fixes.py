"""
Regression tests for the security audit of 2026-12-05.

Each test fails on the code as it was before the fix: another tenant's data
was readable, a webhook could be pointed at an internal address, an API key
could write into another organization, and three guards were open outside
production.
"""
import json
import sys
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException

from app.core.auth import User, get_current_user, verify_firebase_token
from app.core.config import Environment, settings
from app.core.security.rbac import Role, _roles_for
from app.main import app
from app.models.agent_audit import AgentAudit
from app.models.answer import Answer
from app.models.api_key import ApiKey
from app.models.assessment import Assessment, AssessmentStatus
from app.models.connector import Connector
from app.models.evidence import EvidenceLedger
from app.models.organization import Organization
from app.models.score import Score
from app.models.wazuh_config import WazuhConfig
from app.models.webhook import Webhook
from app.services.integrations import deliver_webhook, hash_api_key
from app.services.llm_narrative import LLMNarrativeGenerator
from app.services.pilot_program import PILOT_MILESTONES, activate_pilot, get_pilot

OWN = "own-org"
OTHER = "someone-elses-org"


@pytest.fixture
def orgs(db_session):
    db_session.add(Organization(id=OWN, name="Own Practice", owner_uid="dev-user"))
    db_session.add(Organization(id=OTHER, name="Other Practice", owner_uid="another-user"))
    db_session.commit()


@pytest.fixture
def scored_orgs(db_session, orgs):
    """Both organizations have a completed assessment, so every route has data to return."""
    for org_id in (OWN, OTHER):
        assessment = Assessment(organization_id=org_id, title="Completed", status=AssessmentStatus.COMPLETED,
                                completed_at=datetime.now(timezone.utc))
        db_session.add(assessment)
        db_session.flush()
        db_session.add(Answer(assessment_id=assessment.id, question_id="dc_01", value="80"))
    db_session.commit()


@pytest.mark.parametrize("method,path", [
    ("get", "/api/v1/scoring/continuous/{org}"),
    ("get", "/api/v1/scoring/timeline/{org}"),
    ("post", "/api/v1/scoring/snapshot/{org}"),
    ("get", "/api/v1/scoring/drift/{org}"),
    ("get", "/api/v1/scoring/coverage/{org}"),
    ("get", "/api/v1/mobile/dashboard/{org}"),
    ("get", "/api/v1/mobile/score/{org}"),
    ("get", "/api/v1/mobile/simulations/{org}"),
    ("get", "/api/v1/mobile/alerts/{org}"),
    ("get", "/api/v1/simulations/results/{org}"),
    ("get", "/api/v1/decisions/recommended-actions/{org}"),
    ("get", "/api/v1/policies/violations/{org}"),
    ("get", "/api/v1/technology/inventory/{org}"),
    ("get", "/api/v1/technology/lifecycle/{org}"),
    ("get", "/api/v1/technology/exposure/{org}"),
    ("get", "/api/v1/readiness/drivers?org_id={org}"),
    ("get", "/api/v1/readiness/actions?org_id={org}"),
    ("get", "/api/v1/readiness/ledger?org_id={org}"),
    ("get", "/api/v1/readiness/timeline?org_id={org}"),
    ("get", "/api/v1/telemetry/roi-metrics?org_id={org}"),
    ("get", "/api/v1/evidence/monday-morning?org_id={org}"),
    ("get", "/api/governance/orgs/{org}/pilot/confidence"),
])
def test_another_users_organization_is_not_found(client, scored_orgs, method, path):
    assert getattr(client, method)(path.format(org=OTHER)).status_code == 404
    assert getattr(client, method)(path.format(org=OWN)).status_code == 200


def test_roi_metrics_do_not_fall_back_to_someone_elses_organization(client, db_session):
    db_session.add(Organization(id=OTHER, name="Other Practice", owner_uid="another-user"))
    db_session.commit()
    assert client.get("/api/v1/telemetry/roi-metrics").status_code == 404


def test_evidence_lineage_is_only_for_the_owner(client, orgs, db_session):
    for org_id in (OWN, OTHER):
        db_session.add(EvidenceLedger(org_id=org_id, evidence_hash=f"hash-{org_id}", source_name="wazuh",
                                      event_type="alert", raw_payload={}, timestamp=datetime.now(timezone.utc)))
    db_session.commit()
    lineage = lambda org: client.get(f"/api/v1/evidence/lineage/hash-{org}?org_id={org}").status_code
    assert (lineage(OTHER), lineage(OWN)) == (404, 200)


def test_pilot_changes_are_only_for_the_owner(client, orgs, monkeypatch):
    monkeypatch.setattr("app.services.pilot_program._active_pilots", {})
    milestone = PILOT_MILESTONES[0]["id"]
    for org_id in (OWN, OTHER):
        activate_pilot(org_id)

    def answers(org):
        base = f"/api/governance/orgs/{org}/pilot"
        return [client.post(f"{base}/milestone/{milestone}").status_code,
                client.delete(f"{base}/milestone/{milestone}").status_code,
                client.delete(base).status_code]

    assert answers(OTHER) == [404, 404, 404]
    assert get_pilot(OTHER)["status"] == "active"
    assert answers(OWN) == [200, 200, 204]


def test_wazuh_settings_of_another_organization_cannot_be_replaced(client, orgs, db_session):
    db_session.add(WazuhConfig(org_id=OTHER, wazuh_host="siem.example.com", wazuh_port=55000,
                               wazuh_api_key="their-key", verify_ssl=True))
    db_session.commit()
    response = client.post("/api/v1/connectors/wazuh/connect", json={
        "org_id": OTHER, "manager_host": "attacker.example.com", "port": 55000, "credentials": "replacement-key"})

    assert response.status_code == 404
    db_session.expire_all()
    assert db_session.query(WazuhConfig).filter_by(org_id=OTHER).one().wazuh_host == "siem.example.com"
    assert db_session.query(Connector).filter_by(org_id=OTHER).count() == 0


@pytest.mark.parametrize("method,path,own_status", [
    ("get", "", 200),
    ("post", "", 200),
    ("get", "/audit-{org}", 200),
    ("post", "/audit-{org}/telemetry", 200),
    ("post", "/audit-{org}/run", 200),
    ("post", "/audit-{org}/remediate/AGENT-001", 409),
    ("get", "/audit-{org}/explanation", 200),
    ("get", "/audit-{org}/report", 200),
])
def test_agent_audits_are_only_for_the_owner(client, orgs, db_session, monkeypatch, method, path, own_status):
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: User(uid="dev-user"))
    now = datetime.now(timezone.utc)
    for org_id in (OWN, OTHER):
        # A paid plan, so that the paywall does not answer before the ownership check.
        org = db_session.get(Organization, org_id)
        org.subscription_plan, org.subscription_status = "design-partner", "active"
        db_session.add(AgentAudit(id=f"audit-{org_id}", org_id=org_id, created_by="x", status="CREATED",
                                  audit_window="48h", source_type="splunk", agent_name="Agent",
                                  environment="Production", created_at=now, expires_at=now + timedelta(hours=48)))
    db_session.commit()

    def answer(org):
        body = {"json": {"events": []} if path.endswith("telemetry") else {}} if method == "post" else {}
        return getattr(client, method)(f"/api/orgs/{org}/agent-audits{path.format(org=org)}", **body).status_code

    assert (answer(OTHER), answer(OWN)) == (404, own_status)
    assert db_session.query(AgentAudit).filter_by(org_id=OTHER).count() == 1


def test_control_verification_has_no_shared_fallback_tenant(client):
    # A user without an organization used to land in a tenant shared by everyone.
    assert client.get("/api/v1/verification/summary").status_code == 404


@pytest.mark.parametrize("url", [
    "https://127.0.0.1/hook",
    "https://10.0.0.5/hook",
    "https://169.254.169.254/latest/meta-data/",
    "https://0.0.0.0/hook",
    "https://100.64.0.1/hook",              # CGNAT, missed by the old list
    "https://[::ffff:10.0.0.5]/hook",       # IPv4-mapped IPv6, missed by the old list
    "http://93.184.216.34/hook",            # not HTTPS
])
def test_webhook_delivery_refuses_internal_addresses(url, monkeypatch):
    def no_request(*args, **kwargs):
        raise AssertionError("an outbound request was made")
    monkeypatch.setattr("app.services.integrations.httpx.Client", no_request)

    ok, status_code, error = deliver_webhook(
        Webhook(url=url, secret=None, event_types="[]", org_id=OWN), "assessment.scored", {}
    )
    assert (ok, status_code) == (False, None)
    assert error.startswith("URL validation failed")


def _api_key(db_session, org_id: str) -> str:
    plaintext = f"test-key-{org_id}"
    db_session.add(ApiKey(owner_org_id=org_id, key_hash=hash_api_key(plaintext), prefix="test",
                          scopes=json.dumps(["telemetry:write"]), is_active=True))
    db_session.commit()
    return plaintext


def test_api_key_cannot_write_telemetry_into_another_organization(client, orgs, db_session):
    key = _api_key(db_session, OWN)
    body = {"alert_id": "a-1", "rule_id": "DC-001", "source_integration": "wazuh",
            "raw_telemetry_dump": {"x": 1}}
    post = lambda org: client.post("/api/v1/telemetry/webhook/event", headers={"X-AIRS-API-Key": key},
                                   json={**body, "organization_id": org})
    assert post(OTHER).status_code == 403
    assert post(OWN).status_code != 403


def test_siem_event_from_an_api_key_only_matches_its_own_organization(db_session, orgs):
    from app.models.assessment import Assessment
    from app.models.finding import Finding, Severity
    from app.services.telemetry import SIEMEventPayload, TelemetryVerificationService

    assessment = Assessment(organization_id=OTHER, title="Other assessment")
    db_session.add(assessment)
    db_session.flush()
    db_session.add(Finding(assessment_id=assessment.id, title="Open finding", severity=Severity.HIGH,
                           nist_category="PR.AC-1"))
    db_session.commit()

    payload = SIEMEventPayload(source="wazuh", alert_id="alert-1", rule_id="PR.AC-1",
                               timestamp="2026-12-06T00:00:00Z", raw_data_hash="0" * 64,
                               finding_rule_id="PR.AC-1")
    service = TelemetryVerificationService(db_session)
    assert service._match_finding(payload, OWN)[0] is None
    assert service._match_finding(payload, OTHER)[0] is not None


def test_stripe_webhook_requires_a_signature_outside_local(client, monkeypatch):
    monkeypatch.setattr(settings, "STRIPE_WEBHOOK_SECRET", None)
    monkeypatch.setattr(settings, "ENV", Environment.STAGING)
    response = client.post("/api/billing/webhook", json={"type": "checkout.session.completed"})
    assert response.status_code == 400


def test_role_is_never_read_from_the_email(monkeypatch):
    monkeypatch.setattr(settings, "AUTH_REQUIRED", True)
    assert _roles_for(User(uid="abc123", email="admin@example.com")) == [Role.org_member]
    assert _roles_for(User(uid="mock-abc", email=None)) == [Role.org_member]


def test_mock_auth_is_refused_on_a_standby_deployment(monkeypatch):
    monkeypatch.setitem(sys.modules, "firebase_admin", None)   # makes the import fail
    monkeypatch.setattr(settings, "ENV", Environment.STANDBY)
    with pytest.raises(HTTPException) as refused:
        verify_firebase_token("0123456789abcdef")
    assert refused.value.status_code == 503


@pytest.fixture
def scored_assessments(db_session, orgs):
    """A scored assessment in each organization, keyed by organization id."""
    ids = {}
    for org_id, owner in ((OWN, "dev-user"), (OTHER, "another-user")):
        assessment = Assessment(organization_id=org_id, owner_uid=owner, title="Completed",
                                status=AssessmentStatus.COMPLETED, overall_score=82.0, maturity_level=4,
                                maturity_name="Managed", completed_at=datetime.now(timezone.utc))
        db_session.add(assessment)
        db_session.flush()
        db_session.add(Answer(assessment_id=assessment.id, question_id="dc_01", value="95"))
        for domain_id in ("telemetry_logging", "identity_visibility"):
            db_session.add(Score(assessment_id=assessment.id, domain_id=domain_id, domain_name=domain_id,
                                 score=4.0, weight=25, weighted_score=20.0))
        ids[org_id] = assessment.id
    db_session.commit()
    return ids


@pytest.mark.parametrize("method,suffix,field", [
    ("get", "executive-summary", "executive_summary"),
    ("get", "roadmap", "roadmap"),
    ("post", "narratives", "executive_summary"),
])
def test_narratives_are_returned_to_the_owner_only(client, scored_assessments, method, suffix, field):
    own = getattr(client, method)(f"/api/narratives/{scored_assessments[OWN]}/{suffix}")
    assert own.status_code == 200
    assert own.json()[field]
    assert own.json()["original_score"] == 82.0

    other = getattr(client, method)(f"/api/narratives/{scored_assessments[OTHER]}/{suffix}")
    assert other.status_code == 404


def test_narratives_are_built_from_the_stored_answers_and_scores(client, scored_assessments, monkeypatch):
    seen = {}

    def capture(self, scores, findings, organization_name):
        seen.update(scores=scores, evidence=" ".join(f.evidence for f in findings))
        return self._fallback_roadmap(scores, findings)

    monkeypatch.setattr(LLMNarrativeGenerator, "generate_roadmap_narrative", capture)
    assert client.get(f"/api/narratives/{scored_assessments[OWN]}/roadmap").status_code == 200

    # The context shows percentages; scores are stored on a 0-5 scale.
    assert [d["score"] for d in seen["scores"].domain_scores] == [80.0, 80.0]
    # A healthy domain and 95% EDR coverage must not be reported as gaps.
    assert "domain score is" not in seen["evidence"]
    assert "EDR coverage" not in seen["evidence"]
