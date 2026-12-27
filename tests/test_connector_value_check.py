"""A connector with an unsupported type, auth method or status is never stored.

SQLite accepts any text in these columns, but reading an unknown value back
raises, so one bad row made the whole connector list answer 500 and stopped
the sync sweep and the credential upgrade for every organization.
"""
import pytest

from app.db import durable_mirror as dm
from app.models.connector import Connector
from tests.test_durable_mirror import _cold_start, mirror  # noqa: F401 - mirror is a fixture

ORG = "test-org-123"
URL = f"/api/v1/connectors?org_id={ORG}"
VALID = {
    "connector_type": "veeam",
    "display_name": "Backups",
    "auth_method": "api_key",
    "credentials": {"api_key": "example"},
}


@pytest.fixture
def api(client_with_org, subscribe_org):
    subscribe_org(ORG)
    return client_with_org


def _statuses(api):
    response = api.get(URL)
    assert response.status_code == 200, response.text
    return [c["status"] for c in response.json()["connectors"]]


@pytest.mark.parametrize("field, supported", [("connector_type", "veeam"), ("auth_method", "oauth")])
def test_create_refuses_an_unsupported_value_and_stores_nothing(api, field, supported):
    response = api.post(URL, json={**VALID, field: "gcp"})

    assert response.status_code == 400
    message = response.json()["error"]["message"]
    assert "gcp" in message and supported in message
    assert _statuses(api) == []


def test_update_refuses_an_unsupported_status_and_keeps_the_old_one(api):
    connector_id = api.post(URL, json=VALID).json()["id"]

    response = api.patch(f"/api/v1/connectors/{connector_id}?org_id={ORG}", json={"status": "paused"})

    assert response.status_code == 400
    assert "paused" in response.json()["error"]["message"]
    assert _statuses(api) == ["pending_auth"]


def test_restore_skips_a_stored_connector_with_an_unsupported_type(api, db_session, mirror):  # noqa: F811
    assert api.post(URL, json=VALID).status_code == 201
    store = mirror.collections[dm.collection_name("connectors")]
    good = next(iter(store.values()))
    store["bad"] = {**good, "id": "bad", "connector_type": "gcp"}
    _cold_start(db_session, Connector)

    assert dm.restore_from_mirror(db_session)["connectors"] == 1

    assert _statuses(api) == ["pending_auth"]


def test_filtering_by_an_unknown_type_is_an_empty_list(api):
    response = api.get(f"{URL}&connector_type=gcp")
    assert response.status_code == 200
    assert response.json()["connectors"] == []
