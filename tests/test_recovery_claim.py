"""
"Can we recover?" is answered from backup evidence only.

It used to be yes for every organization without a failed backup check,
including one with nothing connected.
"""
import asyncio
import io
import os
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import httpx
import pytest

os.environ.setdefault("TESTING", "true")
os.environ.setdefault("ENV", "local")

from app.connectors.veeam import VeeamConnector
from app.models.connector import Connector
from app.models.organization import Organization
from app.reports.readiness_source import build_readiness_report
from app.reports.templates import _backup_status, _business_meaning, render_pdf
from app.services.clinic_engine.v2.providers.veeam_provider import VeeamProvider
from app.services.clinic_engine.v2.schema import RawEvent

ORG = "org-recovery"


def _iso(hours_ago):
    return (datetime.now(timezone.utc) - timedelta(hours=hours_ago)).isoformat()


def _job(name, last_ok, status="Success"):
    return RawEvent(
        event_type="veeam.backup_job", source_system="veeam", source_event_id=f"veeam-{name}",
        organization_id=ORG,
        payload={"system_name": name, "last_successful_backup": last_ok, "backup_type": "Backup", "status": status},
    )


@pytest.fixture
def backup_connector(db_session):
    db_session.add(Organization(id=ORG, name="Recovery Clinic", owner_uid="owner-1", org_mode="production"))
    db_session.add(Connector(
        org_id=ORG, connector_type="veeam", display_name="Veeam", status="active", health_status="healthy",
        last_sync_at=datetime.now(timezone.utc), auth_method="api_key", created_by="test",
    ))
    db_session.commit()


def _report(db, events):
    with patch("app.api.clinic.router._fetch_persisted_telemetry", return_value=events):
        return build_readiness_report(db, ORG)[0]


def _answer(report):
    return report.business_continuity.operational_readiness.can_recover


def test_nothing_connected_is_not_known(db_session):
    db_session.add(Organization(id=ORG, name="Recovery Clinic", owner_uid="owner-1", org_mode="production"))
    db_session.commit()
    assert _answer(_report(db_session, [])) is None


def test_connected_backup_system_without_a_job_is_not_known(db_session, backup_connector):
    report = _report(db_session, [])
    assert _answer(report) is None
    assert _backup_status({"readiness": report.model_dump(mode="json")})["state"] == "unknown"


def test_recent_completed_job_is_yes(db_session, backup_connector):
    report = _report(db_session, [_job("ehr", _iso(3))])
    assert _answer(report) is True
    assert _backup_status({"readiness": report.model_dump(mode="json")})["state"] == "pass"


@pytest.mark.parametrize("late", [_job("files", None, "Failed"), _job("files", _iso(30))])
def test_one_failed_or_old_job_is_no(db_session, backup_connector, late):
    assert _answer(_report(db_session, [_job("ehr", _iso(3)), late])) is False


@pytest.mark.parametrize("job,last_ok,evidence", [
    ({"id": "1", "name": "ehr"}, None, 0),  # no result reported: used to become "Success, just now"
    ({"id": "1", "name": "ehr", "lastResult": "None"}, None, 0),
    ({"id": "1", "name": "ehr", "lastResult": "Success"}, None, 0),
    ({"id": "1", "name": "ehr", "lastResult": "Success", "lastRun": "2026-12-28T01:00:00Z"}, "2026-12-28T01:00:00Z", 1),
    ({"id": "1", "name": "ehr", "lastResult": "Failed", "lastRun": "2026-12-28T01:00:00Z"}, None, 1),
])
def test_veeam_job_result_is_never_made_up(job, last_ok, evidence):
    connector = VeeamConnector(org_id=ORG, connector_id="c-1", credentials={"server_url": "https://veeam.test", "api_key": "k"})
    connector._authenticated = True
    client = httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(200, json={"data": [job]})))
    with patch("app.connectors.veeam.httpx.AsyncClient", return_value=client):
        [event] = asyncio.run(connector.sync())

    assert event.payload["last_successful_backup"] == last_ok
    raw = RawEvent(event_type=event.event_type, source_system="veeam", source_event_id=event.source_event_id,
                   organization_id=ORG, payload=event.payload)
    assert len(VeeamProvider.extract([raw])) == evidence


def test_reports_do_not_turn_a_completed_job_into_a_tested_restore(db_session, backup_connector):
    readiness = _report(db_session, [_job("ehr", _iso(3))]).model_dump(mode="json")
    for status in ("safe_to_open", "critical_risk", "action_needed"):
        text = _business_meaning({"readiness": {**readiness, "status": status}})
        assert "Recent backups completed" in text
        assert "restore has not been tested" in text
        assert "would be recoverable" not in text and "can be restored" not in text


def test_board_is_asked_for_a_restore_test_after_backups_complete(db_session, backup_connector):
    pypdf = pytest.importorskip("pypdf")
    readiness = _report(db_session, [_job("ehr", _iso(3))]).model_dump(mode="json")
    pdf = render_pdf("board_story", {"organization": {"name": "Recovery Clinic"}, "readiness": readiness,
                                     "generated_at": readiness["generated_at"], "evidence_hash": "0" * 64})
    text = " ".join(" ".join(page.extract_text() for page in pypdf.PdfReader(io.BytesIO(pdf)).pages).split())
    assert "Require proof of a successful restore test" in text
