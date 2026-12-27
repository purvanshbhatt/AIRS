import pytest
from datetime import datetime, timezone, timedelta
from typing import Dict, Any

from app.models.organization import Organization
from app.models.assessment import Assessment, AssessmentStatus
from app.models.answer import Answer
from app.models.connector import Connector, ConnectorStatus
from app.models.score_snapshot import ScoreSnapshot
from app.models.telemetry_event import TelemetryEvent
from app.services.continuous_scoring import ContinuousScoringEngine
from unittest.mock import patch


@pytest.fixture
def org(db_session):
    org = Organization(name="Test Org Continuous")
    db_session.add(org)
    db_session.commit()
    return org


@pytest.fixture
def assessment(db_session, org):
    a = Assessment(organization_id=org.id, status=AssessmentStatus.COMPLETED, completed_at=datetime.now(timezone.utc) - timedelta(days=5))
    db_session.add(a)
    db_session.commit()
    
    # Add some answers
    answers = [
        Answer(assessment_id=a.id, question_id="dc_01", value="true"),
        Answer(assessment_id=a.id, question_id="dc_02", value="true"),
    ]
    db_session.add_all(answers)
    db_session.commit()
    return a


@patch("app.services.continuous_scoring.calculate_scores")
def test_continuous_scoring_fresh_evidence(mock_calc, db_session, org, assessment):
    mock_calc.return_value = {"overall_score": 85.0, "domains": []}
    engine = ContinuousScoringEngine(db_session)
    
    # Add active connector and recent telemetry
    c = Connector(org_id=org.id, connector_type="github", display_name="GitHub", auth_method="api_key", status=ConnectorStatus.active, encrypted_credentials="123")
    db_session.add(c)
    db_session.commit()
    
    t = TelemetryEvent(org_id=org.id, connector_id=c.id, event_type="test", source_system="github", source_event_id="123", payload_hash="abc", payload={}, processed=True)
    db_session.add(t)
    db_session.commit()
    
    result = engine.calculate_continuous_score(org.id)
    
    assert result["evidence_freshness"] == 1.0
    assert result["telemetry_bonus"] == 1.0
    assert result["stale_penalty"] == 0.0
    assert result["active_connectors"] == 1
    assert result["confidence"] > 0.6  # boosted by connector


@patch("app.services.continuous_scoring.calculate_scores")
def test_continuous_scoring_stale_penalty(mock_calc, db_session, org, assessment):
    mock_calc.return_value = {"overall_score": 85.0, "domains": []}
    engine = ContinuousScoringEngine(db_session)
    
    # Set assessment completed_at to 60 days ago
    assessment.completed_at = datetime.now(timezone.utc) - timedelta(days=60)
    db_session.commit()
    
    result = engine.calculate_continuous_score(org.id)
    
    assert result["evidence_freshness"] < 1.0
    assert result["stale_penalty"] == 10.0  # 60 days = 2 intervals of 5 points
    assert result["active_connectors"] == 0


@patch("app.services.continuous_scoring.calculate_scores")
def test_score_drift_detection(mock_calc, db_session, org, assessment):
    mock_calc.return_value = {"overall_score": 85.0, "domains": []}
    engine = ContinuousScoringEngine(db_session)
    
    # Initial score
    result1 = engine.calculate_continuous_score(org.id)
    snapshot1 = engine.take_snapshot(org.id, "manual")
    
    # Now simulate staleness
    assessment.completed_at = datetime.now(timezone.utc) - timedelta(days=90)
    db_session.commit()
    
    drift = engine.detect_score_drift(org.id)
    assert drift.drift_detected is True
    assert drift.delta < 0
    assert drift.drift_severity in ["medium", "high", "critical"]


@pytest.fixture
def unscored_org(db_session):
    """An organization with one active connector and no completed assessment."""
    org = Organization(name="No Assessment Yet", owner_uid="dev-user")
    db_session.add(org)
    db_session.flush()
    db_session.add(Connector(org_id=org.id, connector_type="github", display_name="GitHub", auth_method="api_key",
                             status=ConnectorStatus.active, encrypted_credentials="123"))
    db_session.commit()
    return org


def test_continuous_score_is_null_without_a_completed_assessment(client, unscored_org):
    response = client.get(f"/api/v1/scoring/continuous/{unscored_org.id}")

    assert response.status_code == 200
    body = response.json()
    for field in ("current_score", "ghi_score", "ghi_grade", "evidence_freshness", "last_assessment_age_days"):
        assert body[field] is None, field
    assert body["confidence"] == 0.0
    assert body["domain_scores"] == {}
    assert body["active_connectors"] == 1


def test_snapshot_is_refused_without_a_completed_assessment(client, db_session, unscored_org):
    response = client.post(f"/api/v1/scoring/snapshot/{unscored_org.id}")

    assert response.status_code == 409
    assert "completed assessment" in response.text
    assert db_session.query(ScoreSnapshot).count() == 0


def test_drift_reports_no_change_without_a_current_score(client, db_session, unscored_org):
    url = f"/api/v1/scoring/drift/{unscored_org.id}"
    no_drift = {"current_score": None, "previous_score": None, "delta": None,
                "drift_detected": False, "drift_severity": None, "contributing_factors": []}

    response = client.get(url)
    assert response.status_code == 200
    assert response.json() == no_drift

    # The assessment behind an older snapshot can be deleted.
    db_session.add(ScoreSnapshot(org_id=unscored_org.id, snapshot_trigger="manual", overall_score=70.0,
                                 ghi_score=70.0, ghi_grade="C", domain_scores={}))
    db_session.commit()
    assert client.get(url).json() == {**no_drift, "previous_score": 70.0}
