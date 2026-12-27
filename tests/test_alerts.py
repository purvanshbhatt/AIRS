"""
Alerts: one push when the verdict changes, a system stops reporting, or an audit is near.
"""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from firebase_admin import messaging

from app.core.config import settings
from app.db import durable_mirror as dm
from app.models.alert import AlertDevice, AlertState
from app.models.audit_calendar import AuditCalendarEntry
from app.models.connector import Connector
from app.models.organization import Organization
from app.services import alerts

ORG = "test-org-123"  # provisioned by the client_with_org fixture
OWNER = "user-with-org"
DEVICES = f"/api/v1/alerts/{ORG}/devices"
RUN = "/api/v1/alerts/run"


@pytest.fixture
def phone(db_session, monkeypatch):
    """An owner with one registered phone, a settable verdict and a recorded outbox."""
    db_session.add(Organization(id=ORG, name="Bright Smiles Dental", owner_uid=OWNER))
    db_session.add(AlertDevice(id="d1", org_id=ORG, user_uid=OWNER, token="token-1"))
    db_session.commit()
    state = SimpleNamespace(verdict="safe_to_open", outbox=[], error=None)

    def send_each(messages):
        responses = [SimpleNamespace(success=state.error is None, exception=state.error) for _ in messages]
        state.outbox += [m for m, r in zip(messages, responses) if r.success]
        return SimpleNamespace(responses=responses)

    monkeypatch.setattr(alerts.messaging, "send_each", send_each)
    monkeypatch.setattr(alerts, "build_readiness_report",
                        lambda db, org_id: (SimpleNamespace(status=SimpleNamespace(value=state.verdict)),))
    return state


def _kinds(phone):
    return [m.data["type"] for m in phone.outbox]


def _connector(db, status):
    connector = Connector(org_id=ORG, connector_type="veeam", display_name="Veeam at Main Street",
                          auth_method="api_key", status=status, encrypted_credentials="{}")
    db.add(connector)
    db.commit()
    return connector


def test_first_run_only_remembers_the_verdict(db_session, phone):
    assert alerts.check_all(db_session) == {"checked": 1, "sent": 0, "failed": 0}
    assert phone.outbox == [] and db_session.get(AlertState, ORG).verdict == "safe_to_open"


@pytest.mark.parametrize("verdict", ["critical_risk", "action_needed", "unknown"])
def test_a_changed_verdict_sends_exactly_one_push(db_session, phone, verdict):
    alerts.check_all(db_session)
    phone.verdict = verdict
    alerts.check_all(db_session)
    alerts.check_all(db_session)

    assert _kinds(phone) == [verdict]


def test_a_system_that_stops_reporting_and_changes_the_verdict_is_one_push(db_session, phone):
    connector = _connector(db_session, "active")
    alerts.check_all(db_session)
    connector.status = "error"
    db_session.commit()
    phone.verdict = "unknown"  # the same outage also makes the verdict unknown
    alerts.check_all(db_session)
    alerts.check_all(db_session)

    assert _kinds(phone) == ["system_silent"]


def test_a_system_that_never_worked_has_not_stopped(db_session, phone):
    alerts.check_all(db_session)
    _connector(db_session, "error")
    alerts.check_all(db_session)

    assert phone.outbox == []


def test_an_audit_two_weeks_away_is_announced_once_per_date(db_session, phone):
    now = datetime.now(timezone.utc)
    audit = AuditCalendarEntry(org_id=ORG, framework="HIPAA", audit_date=now + timedelta(days=15))
    db_session.add(audit)
    db_session.commit()
    alerts.check_all(db_session)
    assert phone.outbox == []

    audit.audit_date = now + timedelta(days=14)
    db_session.commit()
    alerts.check_all(db_session)
    alerts.check_all(db_session)
    assert _kinds(phone) == ["audit_soon"]


def test_an_audit_is_not_lost_when_something_urgent_goes_first(db_session, phone):
    alerts.check_all(db_session)
    db_session.add(AuditCalendarEntry(org_id=ORG, framework="HIPAA",
                                      audit_date=datetime.now(timezone.utc) + timedelta(days=3)))
    db_session.commit()
    phone.verdict = "critical_risk"
    alerts.check_all(db_session)
    alerts.check_all(db_session)

    assert _kinds(phone) == ["critical_risk", "audit_soon"]


def test_a_push_that_could_not_be_sent_is_tried_again(db_session, phone):
    alerts.check_all(db_session)
    phone.verdict, phone.error = "critical_risk", RuntimeError("no network")
    alerts.check_all(db_session)
    phone.error = None
    alerts.check_all(db_session)

    assert _kinds(phone) == ["critical_risk"]


def test_a_phone_without_the_app_is_forgotten(db_session, phone):
    alerts.check_all(db_session)
    phone.verdict, phone.error = "critical_risk", messaging.UnregisteredError("gone")
    alerts.check_all(db_session)

    assert db_session.query(AlertDevice).count() == 0


def test_only_the_current_owner_is_told(db_session, phone):
    db_session.add(AlertDevice(id="d2", org_id=ORG, user_uid="former-owner", token="token-2"))
    db_session.commit()
    alerts.check_all(db_session)
    phone.verdict = "critical_risk"
    alerts.check_all(db_session)

    assert [m.token for m in phone.outbox] == ["token-1"]


def test_the_lock_screen_names_no_person_organisation_or_system(db_session, phone):
    connector = _connector(db_session, "active")
    alerts.check_all(db_session)
    connector.status = "error"
    db_session.commit()
    alerts.check_all(db_session)

    message = phone.outbox[0]
    assert (message.notification.title, message.notification.body) == alerts.TEXTS["system_silent"]
    assert set(message.data) == {"type", "org_id"}


def test_the_verdict_is_the_one_the_today_screen_shows(db_session):
    # Real report, nothing connected: the screen says "unknown", so must the stored verdict.
    db_session.add(Organization(id=ORG, name="Practice", owner_uid=OWNER))
    db_session.add(AlertDevice(id="d1", org_id=ORG, user_uid=OWNER, token="token-1"))
    db_session.commit()
    alerts.check_all(db_session)

    assert db_session.get(AlertState, ORG).verdict == "unknown"


# ── Phones ────────────────────────────────────────────────────────────

def test_a_phone_can_be_registered_and_removed(client_with_org, db_session):
    first = client_with_org.put(DEVICES, json={"token": "fcm:abc"})
    again = client_with_org.put(DEVICES, json={"token": "fcm:abc"})
    assert first.status_code == 200 and first.json() == again.json()
    assert "fcm:abc" not in first.text
    assert db_session.query(AlertDevice).count() == 1

    assert client_with_org.delete(f"{DEVICES}/{first.json()['id']}").status_code == 200
    assert client_with_org.delete(f"{DEVICES}/{first.json()['id']}").status_code == 404
    assert client_with_org.put(DEVICES, json={"token": "has a space"}).status_code == 422


def test_a_phone_that_changes_hands_stops_getting_the_old_alerts(client_with_org, db_session):
    device_id = client_with_org.put(DEVICES, json={"token": "fcm:abc"}).json()["id"]
    row = db_session.get(AlertDevice, device_id)
    row.org_id, row.user_uid = "someone-elses-org", "another-user"
    db_session.commit()

    client_with_org.put(DEVICES, json={"token": "fcm:abc"})
    db_session.expire_all()
    assert (row.org_id, row.user_uid) == (ORG, OWNER)


def test_another_organisations_phones_are_out_of_reach(client_with_org, db_session):
    db_session.add(Organization(id="someone-elses-org", name="Other", owner_uid="another-user"))
    db_session.add(AlertDevice(id="theirs", org_id="someone-elses-org", user_uid="another-user", token="t"))
    db_session.commit()

    assert client_with_org.put("/api/v1/alerts/someone-elses-org/devices", json={"token": "x"}).status_code == 404
    assert client_with_org.delete("/api/v1/alerts/someone-elses-org/devices/theirs").status_code == 404
    assert client_with_org.delete(f"{DEVICES}/theirs").status_code == 404
    assert db_session.query(AlertDevice).count() == 1


# ── The hourly run ────────────────────────────────────────────────────

def _google_says(monkeypatch, claims):
    from app.api.v1 import alerts as routes
    monkeypatch.setattr(settings, "ALERTS_JOB_AUDIENCE", "https://api.example.test")
    monkeypatch.setattr(settings, "ALERTS_JOB_SERVICE_ACCOUNT", "job@example.test")

    def verify(token, request, audience):
        assert audience == "https://api.example.test"
        if claims is None:
            raise ValueError("bad token")
        return claims

    monkeypatch.setattr(routes.id_token, "verify_oauth2_token", verify)


def test_the_run_is_closed_until_it_is_configured(client):
    assert client.post(RUN, headers={"Authorization": "Bearer anything"}).status_code == 404


@pytest.mark.parametrize("claims, status", [
    (None, 401),
    ({"email": "someone@example.test", "email_verified": True}, 403),
    ({"email": "job@example.test", "email_verified": False}, 403),
])
def test_only_the_scheduled_job_may_start_a_run(client, monkeypatch, claims, status):
    _google_says(monkeypatch, claims)
    assert client.post(RUN, headers={"Authorization": "Bearer t"}).status_code == status


def test_a_run_needs_a_bearer_token(client, monkeypatch):
    _google_says(monkeypatch, {"email": "job@example.test", "email_verified": True})
    assert client.post(RUN).status_code == 401


def test_the_run_refreshes_the_systems_and_then_checks(client, monkeypatch):
    from app.api.v1 import alerts as routes
    order = []

    async def sync():
        order.append("sync")

    _google_says(monkeypatch, {"email": "job@example.test", "email_verified": True})
    monkeypatch.setattr(routes.scheduler, "_sync_connectors", sync)
    monkeypatch.setattr(routes, "check_all", lambda db: order.append("check") or {"checked": 0, "sent": 0, "failed": 0})

    response = client.post(RUN, headers={"Authorization": "Bearer t"})
    assert response.status_code == 200, response.text
    assert order == ["sync", "check"] and response.json()["status"] == "done"


def test_phones_and_last_verdict_survive_a_restart_and_are_erased_with_the_organisation():
    for table in ("alert_devices", "alert_states"):
        assert table in {spec.table for spec in dm.MIRROR_SPECS}
        assert dm.org_column_for(table) == "org_id"
