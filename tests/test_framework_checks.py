"""
Live checks per framework: the insurance pack's evidence, grouped by the
HIPAA Security Rule and NIST CSF 2.0 requirement it supports.
"""
import json

import pytest

from app.models.organization import Organization
from app.services.questionnaires.framework_checks import FRAMEWORKS, build_framework_checks
from app.services.questionnaires.insurance_bank import QUESTIONS_BY_ID, TELEMETRY

URL = "/api/v1/questionnaires/frameworks"


def _pack(**values):
    """An answer pack where every check is unverified except those named in ``values``."""
    answers = []
    for qid, question in QUESTIONS_BY_ID.items():
        value = values.get(qid, "not_verified")
        verified = value != "not_verified"
        answers.append({
            "id": qid, "question": question.text, "value": value, "value_label": value, "basis": "because",
            "evidence_source": "Microsoft 365" if verified else None,
            "evidence_time": "2026-12-27T08:00:00+00:00" if verified else None,
            "coverage": {"checked": [], "not_checked": ["something else"]},
        })
    return {"organization": {"id": "o"}, "is_demo": False, "data_label": "Live data",
            "generated_at": "2026-12-27T09:00:00+00:00", "evidence_max_age_hours": 48, "answers": answers}


def _requirement(result, reference):
    return next(r for f in result["frameworks"] for r in f["requirements"] if r["reference"] == reference)


def test_every_mapped_check_is_one_a_connected_system_can_answer():
    mapped = {check for f in FRAMEWORKS for _, _, checks in f["requirements"] for check in checks}

    assert {QUESTIONS_BY_ID[check].mode for check in mapped} == {TELEMETRY}
    # Nothing the systems can prove is left out of the map.
    assert mapped == {qid for qid, q in QUESTIONS_BY_ID.items() if q.mode == TELEMETRY}


@pytest.mark.parametrize("daily, last_run, status", [
    ("yes", "yes", "supported"),
    ("yes", "not_verified", "partly_supported"),
    ("partial", "yes", "partly_supported"),
    ("no", "yes", "needs_attention"),
    ("no", "not_verified", "needs_attention"),
    ("not_verified", "not_verified", "not_verified"),
])
def test_status_of_a_requirement(daily, last_run, status):
    result = build_framework_checks(_pack(BACKUP_DAILY=daily, BACKUP_LAST_RUN=last_run))

    assert _requirement(result, "164.308(a)(7)(ii)(A)")["status"] == status
    assert _requirement(result, "PR.DS-11")["status"] == status


def test_no_evidence_is_never_a_pass_and_nothing_claims_compliance():
    result = build_framework_checks(_pack())

    for framework in result["frameworks"]:
        assert framework["counts"]["not_verified"] == len(framework["requirements"])
        assert framework["counts"]["supported"] == 0
    assert "compliant" not in json.dumps(result).lower().replace("not mean you are compliant", "")


def test_each_check_carries_its_source_and_time():
    check = _requirement(build_framework_checks(_pack(DEVICE_ENCRYPTION="yes")), "PR.DS-01")["checks"][0]

    assert check["id"] == "DEVICE_ENCRYPTION" and check["value"] == "yes"
    assert check["evidence_source"] == "Microsoft 365" and check["evidence_time"] == "2026-12-27T08:00:00+00:00"
    assert check["not_checked"] == ["something else"]


def test_route_answers_the_owner_and_hides_other_organisations(client_with_org, db_session):
    # The route reads the token itself (demo workspaces are open), like the insurance pack.
    from app.core.auth import get_optional_user
    from app.main import app
    from tests.conftest import USER_WITH_ORG, make_auth_override
    app.dependency_overrides[get_optional_user] = make_auth_override(USER_WITH_ORG)
    db_session.add(Organization(id="someone-elses-org", name="Other", owner_uid="another-user"))
    db_session.commit()

    mine = client_with_org.get(URL, params={"org_id": "test-org-123"})
    assert mine.status_code == 200, mine.text
    assert [f["id"] for f in mine.json()["frameworks"]] == ["hipaa_security_rule", "nist_csf_2"]
    assert mine.json()["frameworks"][0]["counts"]["supported"] == 0  # nothing is connected
    assert client_with_org.get(URL, params={"org_id": "someone-elses-org"}).status_code == 404
