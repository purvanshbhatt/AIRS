"""API keys and webhooks a customer creates in Settings survive a restart, and stay gone once removed."""
import json

import pytest
from sqlalchemy import inspect, text

from app.core.security.encryption import generate_encryption_key, get_encryption_service
from app.db import durable_mirror as dm
from app.models.api_key import ApiKey
from app.models.connector import Connector
from app.models.organization import Organization
from app.models.webhook import Webhook
from app.services.data_erasure import erase_organization
from app.services.integrations import IntegrationService, validate_api_key
from tests.test_data_erasure import mirror  # noqa: F401  (fixture: in-memory Firestore)

ORG = "test-org-123"
SECRET = "whsec-PLAINTEXT"


@pytest.fixture(autouse=True)
def _paid_plan(client_with_org, subscribe_org):
    subscribe_org(ORG)


@pytest.fixture
def encryption_key(monkeypatch):
    monkeypatch.setenv("ENCRYPTION_SECRET", generate_encryption_key())
    get_encryption_service.cache_clear()
    yield
    get_encryption_service.cache_clear()


def _restart(db):
    """Cold start: the SQL cache is empty, then restored from the durable copy."""
    for model in (ApiKey, Webhook):
        db.query(model).delete()  # a bulk delete does not reach the mirror
    db.commit()
    db.expire_all()
    assert db.query(ApiKey).count() == 0 and db.query(Webhook).count() == 0
    return dm.restore_from_mirror(db)


def _create_key(client):
    response = client.post(f"/api/orgs/{ORG}/api-keys", json={"scopes": ["scores:read"]})
    assert response.status_code == 201, response.text
    return response.json()


def _create_webhook(client, url="https://hooks.example/airs", secret=SECRET):
    response = client.post(f"/api/orgs/{ORG}/webhooks", json={"url": url, "secret": secret})
    assert response.status_code == 201, response.text
    return response.json()


def _key_status(client, key):
    """403: key refused. 404: key accepted, the organization has no scored assessment."""
    return client.get("/api/external/latest-score", headers={"X-AIRS-API-Key": key["api_key"]}).status_code


# ── Restart ──────────────────────────────────────────────────────────

def test_api_key_still_authenticates_after_a_restart(client_with_org, db_session, mirror):
    key = _create_key(client_with_org)
    assert _key_status(client_with_org, key) == 404

    assert _restart(db_session).get("api_keys") == 1

    assert _key_status(client_with_org, key) == 404
    listed = client_with_org.get(f"/api/orgs/{ORG}/api-keys").json()
    assert [(k["id"], k["prefix"], k["is_active"]) for k in listed] == [(key["id"], key["prefix"], True)]
    # Only the hash and the short display prefix are ever stored.
    assert key["api_key"] not in json.dumps(mirror.collections, default=str)


def test_webhook_and_its_signing_secret_survive_a_restart(client_with_org, db_session, mirror, encryption_key):
    hook = _create_webhook(client_with_org)
    assert SECRET not in json.dumps(mirror.collections, default=str)

    assert _restart(db_session).get("webhooks") == 1

    listed = client_with_org.get(f"/api/orgs/{ORG}/webhooks").json()
    assert [(h["id"], h["url"], h["is_active"]) for h in listed] == [(hook["id"], hook["url"], True)]
    # The receiver checks our signature with this secret, so it must come back as typed.
    assert db_session.get(Webhook, hook["id"]).secret == SECRET


def test_webhook_secret_is_not_copied_when_no_encryption_key_is_loaded(client_with_org, db_session, mirror):
    hook = _create_webhook(client_with_org)
    assert mirror.rows("webhooks")[hook["id"]]["secret"] is None
    assert SECRET not in json.dumps(mirror.collections, default=str)


def test_connector_credentials_are_restored_exactly_as_they_were_stored(client_with_org, db_session, mirror, encryption_key):
    """They are encrypted before the mirror sees them, so restore must not decrypt them."""
    stored = json.dumps(get_encryption_service().encrypt_fields({"value": "{}"}, sensitive_fields={"value"}))
    connector = Connector(org_id=ORG, connector_type="aws", display_name="AWS", auth_method="api_key",
                          status="active", encrypted_credentials=stored)
    db_session.add(connector)
    db_session.commit()
    connector_id = connector.id
    db_session.query(Connector).delete()

    assert _restart(db_session).get("connectors") == 1
    assert db_session.get(Connector, connector_id).encrypted_credentials == stored


# ── Encryption at rest ───────────────────────────────────────────────

def test_webhook_secret_is_encrypted_in_sql_and_older_rows_stay_readable(client_with_org, db_session, encryption_key):
    hook = _create_webhook(client_with_org)
    stored = db_session.execute(text("SELECT secret FROM webhooks WHERE id = :id"), {"id": hook["id"]}).scalar_one()
    assert SECRET not in stored and "encrypted_blob" in json.loads(stored)

    # A row written before the column was encrypted.
    db_session.execute(text("UPDATE webhooks SET secret = 'older-plain-secret' WHERE id = :id"), {"id": hook["id"]})
    db_session.commit()
    db_session.expire_all()
    assert db_session.get(Webhook, hook["id"]).secret == "older-plain-secret"


# ── Revoked and deleted ──────────────────────────────────────────────

def test_revoked_key_and_deleted_webhook_stay_gone_after_a_restart(client_with_org, db_session, mirror):
    kept_key, revoked = _create_key(client_with_org), _create_key(client_with_org)
    kept_hook = _create_webhook(client_with_org, "https://hooks.example/kept")
    deleted = _create_webhook(client_with_org, "https://hooks.example/deleted")
    assert client_with_org.delete(f"/api/api-keys/{revoked['id']}").status_code == 204
    assert client_with_org.delete(f"/api/webhooks/{deleted['id']}").status_code == 204

    _restart(db_session)

    assert _key_status(client_with_org, revoked) == 403
    assert _key_status(client_with_org, kept_key) == 404
    active = [h["id"] for h in client_with_org.get(f"/api/orgs/{ORG}/webhooks").json() if h["is_active"]]
    assert active == [kept_hook["id"]]


def test_revoking_reports_an_error_when_the_durable_copy_cannot_be_removed(client_with_org, db_session, mirror):
    key, hook = _create_key(client_with_org), _create_webhook(client_with_org)
    paths = (f"/api/api-keys/{key['id']}", f"/api/webhooks/{hook['id']}")

    mirror.fail = True
    assert [client_with_org.delete(p).status_code for p in paths] == [503, 503]
    # Off at once in the running service, even though the stored copy is still there.
    assert _key_status(client_with_org, key) == 403
    assert db_session.get(Webhook, hook["id"]).is_active is False

    mirror.fail = False
    assert [client_with_org.delete(p).status_code for p in paths] == [204, 204]
    _restart(db_session)
    assert _key_status(client_with_org, key) == 403
    assert db_session.query(Webhook).filter_by(is_active=True).count() == 0


def test_a_late_write_cannot_bring_back_a_revoked_key_or_deleted_webhook(client_with_org, db_session, mirror):
    """While a deploy overlaps two instances, the old one can still write a row it loaded as active."""
    key, hook = _create_key(client_with_org), _create_webhook(client_with_org)
    stale = {"api_keys": key["id"], "webhooks": hook["id"]}
    copies = {table: dict(mirror.rows(table)[row_id]) for table, row_id in stale.items()}
    assert client_with_org.delete(f"/api/api-keys/{key['id']}").status_code == 204
    assert client_with_org.delete(f"/api/webhooks/{hook['id']}").status_code == 204

    for table, row_id in stale.items():
        mirror.collection(dm.collection_name(table)).document(row_id).set(copies[table])
    _restart(db_session)

    assert _key_status(client_with_org, key) == 403
    assert db_session.query(Webhook).count() == 0
    assert not mirror.rows("api_keys") and not mirror.rows("webhooks")


# ── Organization erasure ─────────────────────────────────────────────

def test_erasing_an_organization_removes_its_keys_and_webhooks_everywhere(client_with_org, db_session, mirror):
    db_session.add(Organization(id="other-org", name="Other", owner_uid="someone-else"))
    db_session.commit()
    others = IntegrationService(db_session)
    other_key = others.create_api_key("other-org")
    other_hook = others.create_webhook("other-org", "https://hooks.example/other")
    key, hook = _create_key(client_with_org), _create_webhook(client_with_org)
    key_copy = dict(mirror.rows("api_keys")[key["id"]])

    erase_organization(db_session, ORG)

    assert [k.id for k in db_session.query(ApiKey)] == [other_key["id"]]
    assert [h.id for h in db_session.query(Webhook)] == [other_hook["id"]]
    assert set(mirror.rows("api_keys")) == {other_key["id"]}
    assert set(mirror.rows("webhooks")) == {other_hook["id"]}

    # A request that was still running writes the key back: a restart must not restore it.
    mirror.collection(dm.collection_name("api_keys")).document(key["id"]).set(key_copy)
    _restart(db_session)
    assert validate_api_key(db_session, key["api_key"]) is None
    assert validate_api_key(db_session, other_key["api_key"]) is not None
    assert key["id"] not in mirror.rows("api_keys")


def test_every_mirrored_table_that_points_at_an_organization_can_be_erased():
    """Erasure skips a mirrored table when its organization column is not known."""
    for spec in dm.MIRROR_SPECS:
        model = dm._model_for_table(spec.table)
        columns = inspect(model).local_table.columns if model is not None else ()
        if any(fk.column.table.name == "organizations" for c in columns for fk in c.foreign_keys):
            assert dm.org_column_for(spec.table), spec.table
