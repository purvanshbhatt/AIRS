"""Durable mirror: committed rows of registered tables go to Firestore and come back."""
import json

import pytest
from sqlalchemy import event
from sqlalchemy.orm import Session

from app.db import durable_mirror as dm
from app.models.ai_attack_answer import AiAttackAnswer
from app.models.audit_calendar import AuditCalendarEntry
from app.models.connector import Connector
from app.models.organization import Organization
from app.models.pilot_request import PilotRequest
from app.models.telemetry_event import TelemetryEvent


class _Doc:
    def __init__(self, store, key):
        self.store, self.key = store, key

    def to_dict(self):
        return dict(self.store[self.key])


class _Ref:
    def __init__(self, store, key):
        self.store, self.key = store, key


class _Collection:
    def __init__(self, store):
        self.store = store

    def document(self, key):
        return _Ref(self.store, key)

    def limit(self, n):
        return self

    def stream(self):
        return [_Doc(self.store, k) for k in list(self.store)]


class _Batch:
    def __init__(self):
        self.ops = []

    def set(self, ref, payload):
        self.ops.append(("set", ref, payload))

    def delete(self, ref):
        self.ops.append(("delete", ref, None))

    def commit(self):
        for op, ref, payload in self.ops:
            if op == "set":
                ref.store[ref.key] = payload
            else:
                ref.store.pop(ref.key, None)


class FakeFirestore:
    def __init__(self):
        self.collections = {}

    def collection(self, name):
        return _Collection(self.collections.setdefault(name, {}))

    def batch(self):
        return _Batch()


@pytest.fixture
def mirror(db_session):
    fake = FakeFirestore()
    dm._client_factory = lambda: fake
    event.listen(Session, "after_flush", dm._after_flush)
    event.listen(Session, "after_commit", dm._after_commit)
    event.listen(Session, "after_rollback", dm._after_rollback)
    yield fake
    event.remove(Session, "after_flush", dm._after_flush)
    event.remove(Session, "after_commit", dm._after_commit)
    event.remove(Session, "after_rollback", dm._after_rollback)
    dm._client_factory = None


def _org(db):
    org = Organization(id="mirror-org", name="Mirror Org", owner_uid="u1")
    db.add(org)
    db.commit()
    return org


def test_commit_mirrors_connector_without_plaintext_secret(db_session, mirror):
    _org(db_session)
    c = Connector(org_id="mirror-org", connector_type="aws", display_name="AWS", auth_method="api_key",
                  status="pending_auth", encrypted_credentials=json.dumps({"aws_secret_access_key": "TOPSECRET"}),
                  config={"aws_region": "us-east-1"})
    db_session.add(c)
    db_session.commit()

    rows = mirror.collections[dm.collection_name("connectors")]
    assert c.id in rows
    stored = rows[c.id]
    assert stored["connector_type"] == "aws" and stored["config"] == {"aws_region": "us-east-1"}
    # No encryption key in tests: the secret must not leave the process in clear text.
    assert "TOPSECRET" not in json.dumps(stored, default=str)
    # Organizations are not a mirrored table.
    assert dm.collection_name("organizations") not in mirror.collections


def test_update_and_rollback(db_session, mirror):
    _org(db_session)
    c = Connector(org_id="mirror-org", connector_type="webhook", display_name="Hook", auth_method="webhook",
                  status="pending_auth", encrypted_credentials="{}")
    db_session.add(c)
    db_session.commit()
    c.status = "active"
    db_session.commit()
    assert mirror.collections[dm.collection_name("connectors")][c.id]["status"] == "active"

    c.status = "error"
    db_session.flush()
    db_session.rollback()
    assert mirror.collections[dm.collection_name("connectors")][c.id]["status"] == "active"


def test_restore_brings_rows_back_and_does_not_remirror(db_session, mirror):
    _org(db_session)
    c = Connector(org_id="mirror-org", connector_type="webhook", display_name="Hook", auth_method="webhook",
                  status="active", encrypted_credentials="{}")
    ev = TelemetryEvent(org_id="mirror-org", connector_id=None, event_type="msp.backup", source_system="webhook",
                        source_event_id="e1", payload_hash="h", payload="{}", severity="low")
    db_session.add_all([c, ev])
    db_session.commit()
    cid, eid = c.id, ev.id

    # Simulate a cold start: the SQL cache is empty, Firestore still has the rows.
    db_session.query(TelemetryEvent).delete()
    db_session.query(Connector).delete()
    db_session.info[dm._SUPPRESS_KEY] = True
    db_session.commit()
    db_session.info.pop(dm._SUPPRESS_KEY, None)
    assert db_session.query(Connector).count() == 0

    def snapshot():
        return json.dumps({k: v for k, v in mirror.collections.items() if v}, default=str, sort_keys=True)

    writes_before = snapshot()
    restored = dm.restore_from_mirror(db_session)
    assert restored.get("connectors") == 1 and restored.get("telemetry_events") == 1
    assert db_session.query(Connector).get(cid).status == "active"
    assert db_session.query(TelemetryEvent).get(eid).source_event_id == "e1"
    assert snapshot() == writes_before


@pytest.mark.parametrize("path, body", [
    ("/api/v1/contact", {"email": "owner@msp.example", "company": "Northside IT"}),
    ("/api/pilot-request", {"company_name": "Northside IT", "team_size": "11-50", "email": "owner@msp.example"}),
    ("/api/v1/pilot-leads", {"company_name": "Northside IT", "contact_name": "Owner", "email": "owner@msp.example"}),
])
def test_inbound_lead_survives_a_restart(client, db_session, mirror, path, body):
    response = client.post(path, json=body)
    assert response.status_code == 201, response.text
    lead_id = response.json()["id"]
    assert mirror.collections[dm.collection_name("pilot_requests")][lead_id]["email"] == "owner@msp.example"

    # Cold start: the SQL cache is empty, Firestore still has the lead.
    db_session.query(PilotRequest).delete()
    db_session.commit()
    assert db_session.get(PilotRequest, lead_id) is None

    assert dm.restore_from_mirror(db_session).get("pilot_requests") == 1
    restored = db_session.get(PilotRequest, lead_id)
    assert restored.email == "owner@msp.example" and restored.company_name == "Northside IT"


def _cold_start(db, *models):
    """The SQL cache is empty again; the durable copy is untouched."""
    for model in models:
        db.query(model).delete()  # a bulk delete does not reach the mirror
    db.commit()
    db.expire_all()


def test_ai_scam_answers_survive_a_restart(client_with_org, db_session, mirror):
    url = "/api/ai-attack-readiness/test-org-123"
    saved = client_with_org.put(url, json={"answers": {"ai_payment_callback": "yes", "ai_code_word": "no"}})
    assert saved.status_code == 200, saved.text

    _cold_start(db_session, AiAttackAnswer)
    assert db_session.query(AiAttackAnswer).count() == 0

    assert dm.restore_from_mirror(db_session).get("ai_attack_answers") == 2
    assert client_with_org.get(url).json() == saved.json()


@pytest.mark.parametrize("audit_type", ["external", "internal"])
def test_audit_dates_survive_a_restart_and_a_deleted_one_stays_deleted(client_with_org, db_session, mirror, audit_type):
    url = "/api/governance/test-org-123/audit-calendar"
    body = {"framework": "HIPAA", "audit_date": "2027-03-01T00:00:00Z", "audit_type": audit_type, "notes": "On site"}
    kept = client_with_org.post(url, json=body)
    assert kept.status_code == 201, kept.text
    removed = client_with_org.post(url, json={**body, "framework": "SOC 2"}).json()
    assert client_with_org.delete(f"{url}/{removed['id']}").status_code == 204

    _cold_start(db_session, AuditCalendarEntry)

    assert dm.restore_from_mirror(db_session).get("audit_calendar") == 1
    entries = client_with_org.get(url).json()["entries"]
    assert [e["id"] for e in entries] == [kept.json()["id"]]
    assert entries[0]["audit_type"] == audit_type
    assert entries[0]["audit_date"].startswith("2027-03-01") and entries[0]["notes"] == "On site"


def test_collections_are_namespaced_per_environment():
    name = dm.collection_name("connectors")
    assert name.endswith("_mirror_connectors") and name != "connectors"
