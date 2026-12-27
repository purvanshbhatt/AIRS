"""
AI apps that were allowed into a customer's Microsoft 365: read from Graph, shown by the AI inventory API.
"""
import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app.connectors.microsoft import EntraAppService, MicrosoftConnector
from app.models.ai_act_system import AIActSystem
from app.models.connector import Connector
from app.models.organization import Organization
from app.models.telemetry_event import TelemetryEvent

BASE = "https://graph.microsoft.com/v1.0"
ORG = "test-org-123"  # provisioned by the client_with_org fixture
URL = f"/api/v1/ai-act/{ORG}/discovered"
MICROSOFT_TENANT = "f8cdef31-a31e-4b4a-93e4-5f571e91255a"


def _app(oid, name, owner="vendor-tenant", kind="Application", publisher=None, enabled=True):
    return {"id": oid, "appId": f"app-{oid}", "displayName": name, "accountEnabled": enabled,
            "servicePrincipalType": kind, "appOwnerOrganizationId": owner,
            "verifiedPublisher": {"displayName": publisher}}


def _grant(client_id, scope, person=None):
    return {"clientId": client_id, "scope": scope, "principalId": person,
            "consentType": "Principal" if person else "AllPrincipals"}


async def _fetch(handler):
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        return await EntraAppService(client, BASE).fetch_ai_apps()


def _graph(apps, grants):
    return lambda request: httpx.Response(
        200, json={"value": apps if request.url.path.endswith("/servicePrincipals") else grants})


@pytest.mark.asyncio
async def test_ai_apps_are_listed_with_what_they_may_read_and_for_whom():
    result = await _fetch(_graph(
        [_app("1", "ChatGPT"), _app("2", "Payroll Sync"), _app("3", "Notes", publisher="Fireflies.AI Corp"),
         _app("4", "Microsoft Copilot", owner=MICROSOFT_TENANT), _app("5", "AI backup identity", kind="ManagedIdentity")],
        [_grant("1", " Mail.Read Files.Read.All", "ann"), _grant("1", "Mail.Read User.Read", "bob"),
         _grant("3", "Calendars.Read"), _grant("2", "Mail.Send")],
    ))

    assert result["ai_apps_state"] == "checked"
    assert result["other_app_count"] == 1  # Payroll Sync; Microsoft's own apps and machine identities are not counted
    chatgpt, notes = result["ai_apps"]
    assert (chatgpt["name"], chatgpt["permissions"]) == ("ChatGPT", ["Files.Read.All", "Mail.Read", "User.Read"])
    assert (chatgpt["granted_for_everyone"], chatgpt["people_count"]) == (False, 2)
    assert (notes["publisher"], notes["granted_for_everyone"], notes["people_count"]) == ("Fireflies.AI Corp", True, 0)
    assert "ann" not in json.dumps(result)  # who agreed is not kept


@pytest.mark.asyncio
@pytest.mark.parametrize("name, looks_like_ai", [
    ("Otter.ai", True), ("Claude", True), ("MyGPT-4 helper", True), ("Read AI", True),
    ("Claudette Salon Booking", False), ("Mail Merge", False), ("Retail Planner", False),
])
async def test_only_names_that_look_like_ai_are_listed(name, looks_like_ai):
    result = await _fetch(_graph([_app("1", name)], []))
    assert bool(result["ai_apps"]) is looks_like_ai


@pytest.mark.asyncio
async def test_every_page_is_read():
    def handler(request):
        if request.url.path.endswith("/oauth2PermissionGrants"):
            return httpx.Response(200, json={"value": []})
        if "skip" in request.url.params:
            return httpx.Response(200, json={"value": [_app("2", "Claude")]})
        return httpx.Response(200, json={"value": [_app("1", "ChatGPT")], "@odata.nextLink": f"{BASE}/servicePrincipals?skip=1"})

    assert [a["name"] for a in (await _fetch(handler))["ai_apps"]] == ["ChatGPT", "Claude"]


@pytest.mark.asyncio
async def test_a_partial_or_refused_read_never_looks_like_no_ai_apps():
    asked = []

    def elsewhere(request):
        asked.append(request.url.host)
        return httpx.Response(200, json={"value": [], "@odata.nextLink": "https://attacker.test/v1.0/servicePrincipals"})

    assert await _fetch(lambda r: httpx.Response(403)) == {"ai_apps_state": "permission_missing"}
    assert await _fetch(lambda r: httpx.Response(500)) == {"ai_apps_state": "read_failed"}
    assert await _fetch(elsewhere) == {"ai_apps_state": "read_failed"}
    assert set(asked) == {"graph.microsoft.com"}  # the sign-in token is never sent to another address


def test_customers_are_not_asked_for_the_extra_permission():
    assert "Directory.Read.All" not in MicrosoftConnector.REQUIRED_PERMISSIONS


# ── What the owner sees ───────────────────────────────────────────────

def _synced(db, payload, status="active", hours_ago=1):
    at = datetime.now(timezone.utc) - timedelta(hours=hours_ago)
    db.add(Connector(org_id=ORG, connector_type="microsoft", display_name="Microsoft 365", auth_method="oauth",
                     status=status, last_sync_at=at))
    db.add(TelemetryEvent(org_id=ORG, event_type="microsoft.telemetry", source_system="microsoft",
                          source_event_id="sync-1", payload_hash="a" * 64, severity="low",
                          payload=json.dumps(payload), created_at=at))
    db.commit()


CHECKED = {"ai_apps_state": "checked", "other_app_count": 4, "ai_apps": [
    {"app_id": "a1", "name": "ChatGPT", "publisher": "OpenAI", "enabled": True, "permissions": ["Mail.Read"],
     "granted_for_everyone": False, "people_count": 2},
    {"app_id": "a2", "name": "Otter.ai", "publisher": None, "enabled": True, "permissions": [],
     "granted_for_everyone": True, "people_count": 0},
]}


def test_the_owner_sees_the_apps_and_which_are_already_in_the_inventory(client_with_org, db_session):
    _synced(db_session, CHECKED)
    db_session.add(AIActSystem(org_id=ORG, name="chatgpt", purpose="Letters", role="deployer", answers="{}",
                               obligation_status="{}"))
    db_session.commit()

    body = client_with_org.get(URL).json()
    assert body["state"] == "checked" and body["as_of"] and body["other_app_count"] == 4
    assert [(a["name"], a["in_inventory"]) for a in body["apps"]] == [("ChatGPT", True), ("Otter.ai", False)]


@pytest.mark.parametrize("payload, status, hours_ago, state", [
    ({"entra_users": []}, "active", 1, "not_checked"),  # synced before this check existed
    ({"ai_apps_state": "permission_missing"}, "active", 1, "permission_missing"),
    ({"ai_apps_state": "read_failed"}, "active", 1, "read_failed"),
    (CHECKED, "error", 1, "failed"),
    (CHECKED, "active", 72, "stale"),
])
def test_when_the_check_did_not_work_the_answer_says_so(client_with_org, db_session, payload, status, hours_ago, state):
    _synced(db_session, payload, status, hours_ago)

    body = client_with_org.get(URL).json()
    assert body["state"] == state and body["message"]
    assert body["apps"] == [] and body["other_app_count"] is None


def test_not_connected_and_other_organisations(client_with_org, db_session):
    db_session.add(Organization(id="someone-elses-org", name="Other", owner_uid="another-user"))
    db_session.commit()

    assert client_with_org.get(URL).json()["state"] == "not_connected"
    assert client_with_org.get("/api/v1/ai-act/someone-elses-org/discovered").status_code == 404
