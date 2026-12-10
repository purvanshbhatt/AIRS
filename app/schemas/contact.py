"""Schemas for Contact Us and Readiness Assessment scheduling."""

from typing import List, Optional
from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from app.core.sanitize import strip_dangerous


class ContactInquiryCreate(BaseModel):
    """Payload for submitting a readiness assessment or contact inquiry."""
    model_config = ConfigDict(populate_by_name=True)

    email: EmailStr
    name: Optional[str] = Field(default=None, max_length=255)
    company: Optional[str] = Field(default=None, max_length=255)
    role: Optional[str] = Field(default="IT / Security Director", max_length=100)
    organization_size: Optional[str] = Field(default="51-200", alias="organizationSize", max_length=64)
    inquiry_type: Optional[str] = Field(default="Clinical Readiness Assessment", alias="inquiryType", max_length=100)
    date: Optional[str] = Field(default=None, max_length=50)
    time_slot: Optional[str] = Field(default=None, alias="timeSlot", max_length=50)
    message: Optional[str] = Field(default=None, max_length=4000)

    @field_validator(
        "name", "company", "role", "organization_size", "inquiry_type", "date", "time_slot", "message",
        mode="before"
    )
    @classmethod
    def sanitize_text(cls, v: Optional[str]) -> Optional[str]:
        return strip_dangerous(v)


class ContactInquiryResponse(BaseModel):
    """Response returned when an inquiry or booking is received."""
    success: bool = True
    id: str
    message: str
    calendar_url: str
    scheduled_date: Optional[str] = None
    scheduled_time: Optional[str] = None
    email: str


class HubInfo(BaseModel):
    city: str
    address: str


class ScheduleConfigResponse(BaseModel):
    """Configuration for the interactive readiness assessment calendar."""
    calendar_url: str
    duration_minutes: int
    title: str
    host_name: str
    host_email: str
    available_slots: List[str]
    timezone: str
    hubs: List[HubInfo]
