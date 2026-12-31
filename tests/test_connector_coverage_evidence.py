"""
What a connector covers, how sure we are and how many are healthy come from
what the connectors delivered. They used to be fixed text and fixed numbers.
"""
import os
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

os.environ.setdefault("TESTING", "true")
os.environ.setdefault("ENV", "local")

from app.models.connector import Connector
from app.models.organization import Organization
from app.reports.readiness_source import build_readiness_report
from app.reports.templates import HIPAA_MAP, INSURANCE_CONTROLS, _area_state, _backup_status
from app.services.clinic_engine.v2.schema import RawEvent

ORG = "org-coverage"


def _event(event_type, payload):
    return RawEvent(event_type=event_type, source_system=event_type.split(".")[0], source_event_id=event_type,
                    organization_id=ORG, payload=payload)


USER = {"user_id": "u-1", "display_name": "Dana", "mfa_enforced": True, "account_enabled": True}
EVENTS = {
    "microsoft": _event("microsoft.telemetry", {"entra_users": [USER], "intune_devices": [], "defender_alerts": []}),
    "veeam": _event("veeam.backup_job", {"system_name": "ehr", "status": "Failed", "backup_type": "Backup", "last_successful_backup": None}),
    "wazuh": _event("wazuh.agent_status", {"agent_id": "1", "agent_name": "front-desk", "status": "active"}),
    "wazuh_scan": _event("wazuh.vulnerability", {"agent_id": "1", "cve": "CVE-2026-1", "severity": "High"}),
    "aws": _event("aws.iam.credential_report", {"account_id": "1", "iam_users": [USER]}),
}


def _connect(db, connector_type, status="active", health="healthy", hours=0):
    if db.query(Organization).filter(Organization.id == ORG).first() is None:
        db.add(Organization(id=ORG, name="Coverage Clinic", owner_uid="owner-1", org_mode="production"))
    synced = None if hours is None else datetime.now(timezone.utc) - timedelta(hours=hours)
    db.add(Connector(org_id=ORG, connector_type=connector_type, display_name=connector_type, status=status,
                     health_status=health, last_sync_at=synced, auth_method="api_key", created_by="test"))
    db.commit()


def _report(db, events=()):
    with patch("app.api.clinic.router._fetch_persisted_telemetry", return_value=list(events)):
        return build_readiness_report(db, ORG)[0]


@pytest.mark.parametrize("connector_type,event,covers", [
    ("microsoft", "microsoft", ["User accounts"]),  # no device arrived, and email is never read
    ("veeam", "veeam", ["Backup jobs"]),
    ("wazuh", "wazuh", ["Devices"]),  # not network logs
    ("aws", "aws", ["User accounts"]),
    ("aws_security_hub", "aws", ["User accounts"]),
])
def test_connector_covers_what_it_delivered(db_session, connector_type, event, covers):
    _connect(db_session, connector_type)
    report = _report(db_session, [EVENTS[event]])

    assert [(c.coverage, c.missing_visibility) for c in report.connectors] == [(covers, [])]
    assert [e.detail for e in report.timeline if e.icon == "info"] == [f"Covers: {', '.join(covers)}"]


def test_connector_that_delivered_nothing_covers_nothing(db_session):
    _connect(db_session, "microsoft")
    _connect(db_session, "wazuh")
    report = _report(db_session, [EVENTS["microsoft"]])
    assert {c.name: c.coverage for c in report.connectors} == {"Microsoft 365": ["User accounts"], "Security Monitor": []}


@pytest.mark.parametrize("connector_type,event,areas", [
    ("microsoft", "microsoft", ["Users & Identities"]),  # no device arrived, and no check looks at MFA
    ("wazuh", "wazuh", ["Devices & Endpoints"]),  # no vulnerability scan, and network traffic is never read
    ("wazuh", "wazuh_scan", ["Vulnerability Scanning"]),
    ("veeam", "veeam", ["Backup & Recovery"]),
    ("aws", "aws", ["Cloud Security"]),
    ("aws_security_hub", "aws", ["Cloud Security"]),
])
def test_area_is_monitored_only_by_evidence_that_arrived(db_session, connector_type, event, areas):
    _connect(db_session, connector_type)
    coverage = _report(db_session, [EVENTS[event]]).coverage
    assert [a.area for a in coverage.monitored] == areas
    assert coverage.coverage_pct == 100 * len(areas) // 12


def test_connected_systems_that_delivered_nothing_monitor_nothing(db_session):
    for connector_type in ("microsoft", "wazuh", "veeam", "aws", "splunk"):
        _connect(db_session, connector_type)
    coverage = _report(db_session).coverage
    assert (coverage.monitored, coverage.coverage_pct) == ([], 0)


def test_area_names_the_connector_that_delivered(db_session):
    _connect(db_session, "microsoft")
    _connect(db_session, "wazuh")
    monitored = _report(db_session, [EVENTS["wazuh"]]).coverage.monitored
    assert [(a.area, a.source) for a in monitored] == [("Devices & Endpoints", "Security Monitor")]


@pytest.mark.parametrize("mfa_enforced", [True, False])
def test_reports_do_not_call_mfa_or_passwords_monitored(db_session, mfa_enforced):
    """No check looks at either, so the account list alone proves nothing."""
    _connect(db_session, "microsoft")
    event = _event("microsoft.telemetry", {"entra_users": [dict(USER, mfa_enforced=mfa_enforced)]})
    snapshot = {"readiness": _report(db_session, [event]).model_dump(mode="json")}
    rows = [row[1:] for row in HIPAA_MAP] + INSURANCE_CONTROLS
    claims = {name: _area_state(snapshot, areas, categories, keys)["state"]
              for name, areas, categories, keys in rows if "MFA" in name or "Multi-factor" in name or "Password" in name}
    assert len(claims) == 3
    assert set(claims.values()) == {"unknown"}


def test_report_does_not_call_a_silent_backup_system_disconnected(db_session):
    _connect(db_session, "veeam")
    status = _backup_status({"readiness": _report(db_session).model_dump(mode="json")})
    assert status["state"] == "unknown"
    assert "connected backup system has not reported a completed job" in status["label"]
    assert status["detail"] == "Source: Backup System"


@pytest.mark.parametrize("health,hours,confidence", [
    ("healthy", 0, 100), ("degraded", 0, 80), ("healthy", 4, 80), ("degraded", 48, 50), ("healthy", None, 0),
])
def test_confidence_follows_health_and_age(db_session, health, hours, confidence):
    _connect(db_session, "wazuh", health=health, hours=hours)
    assert [c.confidence_pct for c in _report(db_session).connectors] == [confidence]


@pytest.mark.parametrize("connectors,share", [
    ([], 0),
    ([("active", "healthy")], 100),
    ([("active", "healthy"), ("active", "degraded")], 50),
    ([("active", "healthy"), ("error", "unreachable")], 50),  # a failed connector is not left out
    ([("active", "healthy"), ("inactive", None), ("pending_auth", None)], 100),
])
def test_connector_health_is_the_share_that_is_healthy(db_session, connectors, share):
    for connector_type, (status, health) in zip(("wazuh", "veeam", "microsoft"), connectors):
        _connect(db_session, connector_type, status=status, health=health)
    assert _report(db_session).connector_health_pct == share
