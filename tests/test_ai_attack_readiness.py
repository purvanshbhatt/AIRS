"""AI attack readiness check: deterministic evaluation and its API."""
import pytest

from app.models.organization import Organization
from app.services.ai_attack_readiness import CONTROLS, evaluate, normalise_answer

OWN = "own-clinic"
OTHER = "someone-elses-org"
URL = "/api/ai-attack-readiness"


@pytest.fixture
def orgs(db_session):
    db_session.add(Organization(id=OWN, name="Own Clinic", owner_uid="dev-user", processes_phi=True))
    db_session.add(Organization(id=OTHER, name="Other Shop", owner_uid="another-user"))
    db_session.commit()


# ── evaluation ──────────────────────────────────────────────────────────

def test_every_control_cites_a_source_and_has_a_fix():
    ids = [c["id"] for c in CONTROLS]
    assert len(ids) == len(set(ids))
    for c in CONTROLS:
        assert c["source"]["url"].startswith("https://")
        assert c["fix"] and c["question"].endswith("?")
        assert c["severity"] in {"critical", "high", "medium"}


def test_patient_data_control_only_applies_to_orgs_with_patient_data():
    assert "ai_phi_baa" in [c["id"] for c in evaluate({}, handles_patient_data=True)["controls"]]
    assert "ai_phi_baa" not in [c["id"] for c in evaluate({}, handles_patient_data=False)["controls"]]


def test_answers_map_to_statuses_and_gaps_come_most_severe_first():
    result = evaluate(
        {
            "ai_scam_training": "no",          # medium
            "ai_code_word": "no",              # high
            "ai_phi_baa": "no",                # critical
            "ai_phishing_resistant_mfa": "yes",
            "ai_agent_approval": "na",
            "ai_assistant_access": "unsure",
        },
        handles_patient_data=True,
    )
    status = {c["id"]: c["status"] for c in result["controls"]}
    assert status["ai_phishing_resistant_mfa"] == "in_place"
    assert status["ai_agent_approval"] == "not_applicable"
    assert status["ai_assistant_access"] == "not_answered"
    assert status["ai_payment_callback"] == "not_answered"
    assert result["top_gaps"] == ["ai_phi_baa", "ai_code_word", "ai_scam_training"]
    assert result["summary"] == {"applicable": 8, "in_place": 1, "gaps": 3, "critical_gaps": 1, "not_answered": 4}


def test_not_applicable_is_refused_where_a_control_always_applies():
    assert normalise_answer("ai_payment_callback", "na") is None
    assert normalise_answer("ai_agent_approval", "na") == "na"
    assert normalise_answer("ai_payment_callback", " YES ") == "yes"
    assert normalise_answer("ai_payment_callback", "maybe") is None
    assert normalise_answer("not_a_control", "yes") is None


# ── API ─────────────────────────────────────────────────────────────────

def test_answers_are_saved_and_read_back(client, orgs):
    first = client.get(f"{URL}/{OWN}")
    assert first.status_code == 200
    assert first.json()["summary"]["not_answered"] == 9  # clinic: all nine controls apply

    saved = client.put(f"{URL}/{OWN}", json={"answers": {"ai_payment_callback": "no", "ai_code_word": "yes"}})
    assert saved.status_code == 200
    assert saved.json()["top_gaps"] == ["ai_payment_callback"]

    changed = client.put(f"{URL}/{OWN}", json={"answers": {"ai_payment_callback": "yes"}})
    assert changed.json()["summary"]["in_place"] == 2
    assert client.get(f"{URL}/{OWN}").json()["summary"]["gaps"] == 0


def test_bad_answers_are_rejected_and_nothing_is_saved(client, orgs):
    res = client.put(f"{URL}/{OWN}", json={"answers": {"ai_payment_callback": "na", "made_up": "yes"}})
    assert res.status_code == 422
    assert "made_up" in res.text and "ai_payment_callback" in res.text  # both problems are named
    assert client.get(f"{URL}/{OWN}").json()["summary"]["not_answered"] == 9


def test_another_tenants_checklist_is_not_found(client, orgs):
    assert client.get(f"{URL}/{OTHER}").status_code == 404
    assert client.put(f"{URL}/{OTHER}", json={"answers": {"ai_code_word": "yes"}}).status_code == 404


def test_demo_workspace_is_read_only(client):
    res = client.get(f"{URL}/demo-acme-health")
    assert res.status_code == 200
    assert res.json()["demo"] is True
    assert res.json()["summary"]["gaps"] > 0
    assert client.put(f"{URL}/demo-acme-health", json={"answers": {"ai_code_word": "yes"}}).status_code == 403
