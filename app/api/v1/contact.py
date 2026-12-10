"""
Contact & Readiness Assessment intake and scheduling endpoints.

Endpoints:
  GET  /api/v1/contact/schedule-config — Returns Google Calendar appointment URL, slots, and hub details
  GET  /api/v1/contact/schedule        — HTTP 307 Redirect directly to user's Google Calendar appointment schedule
  POST /api/v1/contact                — Stores lead into pilot_requests and returns confirmation + calendar link
"""

import logging
import uuid
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import RedirectResponse
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.models.pilot_request import PilotRequest
from app.schemas.contact import (
    ContactInquiryCreate,
    ContactInquiryResponse,
    ScheduleConfigResponse,
    HubInfo,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/contact", tags=["contact"])

GOOGLE_CALENDAR_URL = "https://calendar.app.google/vbUjPapsiusHPccz8"


@router.get(
    "/schedule-config",
    response_model=ScheduleConfigResponse,
    summary="Get Readiness Assessment Schedule Configuration",
    description="Returns the configured Google Calendar schedule link, assessment duration, time slots, and enterprise hubs.",
)
async def get_schedule_config() -> ScheduleConfigResponse:
    return ScheduleConfigResponse(
        calendar_url=GOOGLE_CALENDAR_URL,
        duration_minutes=15,
        title="Clinical Infrastructure Readiness Assessment",
        host_name="ResilAI Solutions Team",
        host_email="secure@resilai.com",
        available_slots=["09:00 AM", "10:30 AM", "01:15 PM", "03:45 PM"],
        timezone="EST (UTC-5)",
        hubs=[
            HubInfo(city="New York", address="One World Trade Center, Suite 4500"),
            HubInfo(city="Austin", address="Innovation District, Building C"),
        ],
    )


@router.get(
    "/schedule",
    response_class=RedirectResponse,
    status_code=status.HTTP_307_TEMPORARY_REDIRECT,
    summary="Direct Redirect to Google Calendar Schedule",
)
async def redirect_to_calendar():
    """Redirects directly to the user's Google Calendar appointment schedule."""
    return RedirectResponse(url=GOOGLE_CALENDAR_URL, status_code=status.HTTP_307_TEMPORARY_REDIRECT)


@router.post(
    "",
    response_model=ContactInquiryResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Submit Contact or Readiness Assessment Inquiry",
    description="Captures inquiry details into database and returns confirmation with Google Calendar integration link.",
)
async def create_contact_inquiry(
    data: ContactInquiryCreate,
    db: Session = Depends(get_db),
) -> ContactInquiryResponse:
    lead_id = str(uuid.uuid4())
    company_val = data.company or "Independent / Clinic"
    contact_name_val = data.name or data.email.split("@")[0]

    # Format meeting and inquiry details for audit trail
    details_parts = []
    if data.date or data.time_slot:
        details_parts.append(f"Preferred Slot: {data.date or 'TBD'} at {data.time_slot or 'TBD'}")
    if data.inquiry_type:
        details_parts.append(f"Inquiry Type: {data.inquiry_type}")
    if data.role:
        details_parts.append(f"Role: {data.role}")
    if data.message:
        details_parts.append(f"Message: {data.message}")
    ai_desc = " | ".join(details_parts) if details_parts else None

    try:
        lead = PilotRequest(
            id=lead_id,
            company_name=company_val,
            contact_name=contact_name_val,
            email=str(data.email),
            team_size=data.organization_size or "51-200",
            industry="Healthcare / Life Sciences",
            company_size=data.organization_size or "51-200",
            current_security_tools=f"Inquiry: {data.inquiry_type or 'Readiness Assessment'}",
            ai_usage_description=ai_desc,
        )
        db.add(lead)
        db.commit()
    except SQLAlchemyError:
        # A lead that was not stored is lost. Say so, so the visitor can retry
        # or write to us directly; never confirm a message nobody will read.
        db.rollback()
        logger.exception("Contact inquiry %s could not be stored", lead_id)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="We could not save your message. Please try again in a moment.",
        )

    return ContactInquiryResponse(
        success=True,
        id=lead_id,
        message="Clinical Readiness Assessment inquiry received.",
        calendar_url=GOOGLE_CALENDAR_URL,
        scheduled_date=data.date,
        scheduled_time=data.time_slot,
        email=str(data.email),
    )
