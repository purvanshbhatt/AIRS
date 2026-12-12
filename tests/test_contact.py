"""
Tests for /api/v1/contact endpoints:
  - GET  /api/v1/contact/schedule-config
  - GET  /api/v1/contact/schedule
  - POST /api/v1/contact
"""

import pytest
from sqlalchemy.exc import SQLAlchemyError

from app.models.pilot_request import PilotRequest

GOOGLE_CALENDAR_URL = "https://calendar.app.google/vbUjPapsiusHPccz8"


def test_contact_schedule_config(client):
    """GET /api/v1/contact/schedule-config returns calendar_url and available slots."""
    response = client.get("/api/v1/contact/schedule-config")
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["calendar_url"] == GOOGLE_CALENDAR_URL
    assert data["duration_minutes"] == 15
    assert len(data["available_slots"]) >= 4
    assert data["hubs"] == []
    assert data["host_email"].endswith("@resilai.org")


def test_contact_schedule_redirect(client):
    """GET /api/v1/contact/schedule redirects directly to Google Calendar URL."""
    response = client.get("/api/v1/contact/schedule", follow_redirects=False)
    assert response.status_code in (302, 307)
    assert response.headers.get("location") == GOOGLE_CALENDAR_URL


def test_contact_inquiry_submission(client):
    """POST /api/v1/contact records inquiry and returns calendar link."""
    payload = {
        "name": "Dr. Aris Thorne",
        "email": "thorne@stjudeshealth.org",
        "company": "St. Jude Clinical Network",
        "role": "Chief Medical Information Officer",
        "organizationSize": "201-1000",
        "inquiryType": "Clinical Readiness Assessment",
        "date": "2024-11-04",
        "timeSlot": "10:30 AM",
        "message": "Assessing Epic EMR disaster recovery readiness across 4 regional clinics.",
    }
    response = client.post("/api/v1/contact", json=payload)
    assert response.status_code == 201, response.text
    data = response.json()
    assert data["success"] is True
    assert "id" in data
    assert data["calendar_url"] == GOOGLE_CALENDAR_URL
    assert data["email"] == "thorne@stjudeshealth.org"
    assert data["scheduled_date"] == "2024-11-04"
    assert data["scheduled_time"] == "10:30 AM"


def test_contact_inquiry_minimal_email_only(client):
    """POST /api/v1/contact works with minimal payload (just email)."""
    payload = {
        "email": "director@healthsystems.example",
    }
    response = client.post("/api/v1/contact", json=payload)
    assert response.status_code == 201, response.text
    data = response.json()
    assert data["success"] is True
    assert data["calendar_url"] == GOOGLE_CALENDAR_URL


def test_contact_inquiry_is_stored(client, db_session):
    """A submitted inquiry is persisted, not only acknowledged."""
    response = client.post(
        "/api/v1/contact",
        json={"email": "owner@msp.example", "company": "Northside IT"},
    )
    assert response.status_code == 201, response.text

    stored = db_session.get(PilotRequest, response.json()["id"])
    assert stored is not None
    assert stored.email == "owner@msp.example"
    assert stored.company_name == "Northside IT"


def test_contact_inquiry_reports_failure_when_not_stored(client, db_session, monkeypatch):
    """If the inquiry cannot be saved the caller is told; a lost lead is never a success."""

    def fail_commit() -> None:
        raise SQLAlchemyError("database unavailable")

    monkeypatch.setattr(db_session, "commit", fail_commit)

    response = client.post("/api/v1/contact", json={"email": "owner@msp.example"})

    assert response.status_code == 503, response.text
    assert response.json().get("success") is not True
