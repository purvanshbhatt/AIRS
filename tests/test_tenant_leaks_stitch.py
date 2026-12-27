"""Cross-tenant leaks reported by Stitch Loop (Harden Application Security, 16 Dec 2026).

Each test reads another tenant's data the way the reported proof did, and expects nothing.
"""
import json
from datetime import datetime, timezone

import pytest
from starlette.websockets import WebSocketDisconnect

from app.core.config import settings
from app.models.organization import Organization
from app.models.telemetry_event import TelemetryEvent
from app.sentinel.evidence.models import TelemetryEvidence
from app.sentinel.twin.models import SentinelSimulation

OWN = "own-org"
OTHER = "someone-elses-org"


@pytest.fixture
def orgs(db_session):
    db_session.add(Organization(id=OWN, name="Own Practice", owner_uid="dev-user"))
    db_session.add(Organization(id=OTHER, name="Other Practice", owner_uid="another-user"))
    db_session.commit()


def _evidence(db, org_id, title):
    event = TelemetryEvent(
        org_id=org_id, event_type="alert", source_system="splunk",
        source_event_id=title, payload_hash="0" * 64,
    )
    db.add(event)
    db.flush()
    db.add(TelemetryEvidence(
        source="splunk", event_type="alert", evidence_type="missing_mfa", severity="high",
        title=title, timestamp=datetime.now(timezone.utc), raw_event_reference=event.id,
    ))
    db.commit()


# ── /ws/telemetry ───────────────────────────────────────────────────────

def _ws_answer(client, query):
    with client.websocket_connect(f"/ws/telemetry{query}") as ws:
        ws.send_text(json.dumps({"token": None}))
        return json.loads(ws.receive_text())


@pytest.mark.parametrize("query", [f"?org_id={OTHER}", "", "?org_id=does-not-exist"])
def test_telemetry_socket_refuses_an_org_the_caller_does_not_own(client, orgs, query):
    assert _ws_answer(client, query) == {"error": "Not authorized"}


def test_telemetry_socket_needs_a_token_when_auth_is_required(client, orgs, monkeypatch):
    monkeypatch.setattr(settings, "AUTH_REQUIRED", True)
    assert _ws_answer(client, f"?org_id={OWN}") == {"error": "Not authorized"}


def test_telemetry_socket_serves_the_callers_own_org(client, orgs):
    assert "error" not in _ws_answer(client, f"?org_id={OWN}")


# ── Legacy Wazuh endpoints ──────────────────────────────────────────────

@pytest.mark.parametrize("path", [
    "/api/integrations/wazuh/agent-status",
    "/api/integrations/wazuh/vulnerabilities",
])
def test_wazuh_endpoints_hide_another_tenant(client, orgs, path):
    assert client.get(path, params={"org_id": OTHER}).status_code == 404
    # Own org: not configured yet, but not hidden.
    assert client.get(path, params={"org_id": OWN}).status_code == 400


# ── Sentinel ────────────────────────────────────────────────────────────

def test_sentinel_evidence_and_status_only_count_own_tenant(client, orgs, db_session):
    _evidence(db_session, OWN, "own finding")
    _evidence(db_session, OTHER, "other tenant finding")

    evidence = client.get("/api/sentinel/evidence", params={"org_id": OWN}).json()
    assert [e["evidence_type"] for e in evidence] == ["missing_mfa"]
    assert client.get("/api/sentinel/status", params={"org_id": OWN}).json()["active_evidence_count"] == 1


def test_sentinel_report_of_another_tenants_simulation_is_not_found(client, orgs, db_session):
    sim = SentinelSimulation(org_id=OTHER, scenario_type="ransomware", readiness_impact_score=40.0,
                             simulation_context={"base_score": 80})
    db_session.add(sim)
    db_session.commit()

    assert client.get(f"/api/sentinel/reports/{sim.id}", params={"org_id": OWN}).status_code == 404
