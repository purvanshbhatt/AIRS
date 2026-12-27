"""
Suspicious-request log: what someone asked for, how it was checked, what was decided.
"""
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from app.db import durable_mirror as dm
from app.models.organization import Organization
from app.models.request_check import RequestCheck

OWN_ORG = "test-org-123"  # provisioned by the client_with_org fixture
OTHER_ORG = "someone-elses-org"
BASE = f"/api/v1/request-checks/{OWN_ORG}"


def _payload(**changes):
    return {
        "id": str(uuid4()),
        "channel": "phone",
        "asked_for": "money",
        "called_back": True,
        "code_word": "matched",
        "decision": "refused",
        "checked_at": "2026-12-27T09:30:00+01:00",
        **changes,
    }


def test_a_check_is_saved_and_listed_newest_first(client_with_org):
    older = client_with_org.post(BASE, json=_payload(checked_at="2026-12-20T10:00:00Z"))
    newer = client_with_org.post(BASE, json=_payload(channel="email"))

    assert older.status_code == newer.status_code == 201, newer.text
    assert newer.json()["checked_at"] == "2026-12-27T08:30:00+00:00"  # always given back in UTC
    listed = client_with_org.get(BASE).json()
    assert [c["id"] for c in listed["checks"]] == [newer.json()["id"], older.json()["id"]]
    assert listed["total"] == 2 and listed["called_back"] == 2 and listed["with_concern"] == 0


@pytest.mark.parametrize("changes, concern", [
    ({"decision": "went_ahead", "called_back": True, "code_word": "matched"}, None),
    ({"decision": "went_ahead", "called_back": True, "code_word": "not_asked"}, None),
    ({"decision": "went_ahead", "called_back": False, "code_word": "matched"}, "no_call_back"),
    ({"decision": "went_ahead", "called_back": True, "code_word": "did_not_match"}, "code_word_failed"),
    ({"decision": "refused", "called_back": False, "code_word": "did_not_match"}, None),
])
def test_going_ahead_without_a_real_check_is_marked(client_with_org, changes, concern):
    assert client_with_org.post(BASE, json=_payload(**changes)).json()["concern"] == concern
    assert client_with_org.get(BASE).json()["with_concern"] == (1 if concern else 0)


def test_sending_the_same_check_again_does_not_store_it_twice(db_session, client_with_org):
    # The app saves offline and may send a check again after a lost reply.
    body = _payload()
    first, second = client_with_org.post(BASE, json=body), client_with_org.post(BASE, json=body)

    assert (first.status_code, second.status_code) == (201, 200)
    assert first.json() == second.json()
    assert db_session.query(RequestCheck).count() == 1


@pytest.mark.parametrize("bad", [
    {"id": "not-a-uuid"},
    {"channel": "pigeon"},
    {"asked_for": "everything"},
    {"code_word": "maybe"},
    {"decision": "waiting"},
    {"checked_at": "2026-12-27T09:30:00"},  # no time zone
    {"checked_at": (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()},
    {"patient_name": "Jane"},  # nothing outside the fixed fields is accepted
])
def test_bad_input_is_rejected_and_nothing_is_stored(db_session, client_with_org, bad):
    assert client_with_org.post(BASE, json=_payload(**bad)).status_code == 422
    assert db_session.query(RequestCheck).count() == 0


def test_another_organisations_log_cannot_be_read_or_written(db_session, client_with_org):
    db_session.add(Organization(id=OTHER_ORG, name="Other Practice", owner_uid="another-user"))
    theirs = RequestCheck(id=str(uuid4()), org_id=OTHER_ORG, channel="phone", asked_for="money", called_back=True,
                          code_word="matched", decision="refused", checked_at=datetime.now(timezone.utc))
    db_session.add(theirs)
    db_session.commit()

    assert client_with_org.get(f"/api/v1/request-checks/{OTHER_ORG}").status_code == 404
    assert client_with_org.post(f"/api/v1/request-checks/{OTHER_ORG}", json=_payload()).status_code == 404
    # Reusing their id must not return their record.
    assert client_with_org.post(BASE, json=_payload(id=theirs.id)).status_code == 409
    assert client_with_org.get(BASE).json()["total"] == 0


def test_the_log_is_copied_to_durable_storage_and_erased_with_the_organisation():
    assert "request_checks" in {spec.table for spec in dm.MIRROR_SPECS}
    assert dm.org_column_for("request_checks") == "org_id"
