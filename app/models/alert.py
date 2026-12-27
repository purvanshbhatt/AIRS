"""
Phones that get alerts, and what each organisation was last told.
"""

from sqlalchemy import Column, DateTime, String, Text
from sqlalchemy.sql import func

from app.db.database import Base


class AlertDevice(Base):
    """One phone. The id is a hash of its push token, so a phone belongs to one account at a time."""

    __tablename__ = "alert_devices"

    id = Column(String(64), primary_key=True)
    org_id = Column(String(64), nullable=False, index=True)
    user_uid = Column(String(128), nullable=False)
    token = Column(Text, nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())


class AlertState(Base):
    """What the last run saw. Without it every restart would announce the same thing again."""

    __tablename__ = "alert_states"

    org_id = Column(String(64), primary_key=True)
    verdict = Column(String(20), nullable=False)
    reporting = Column(Text, nullable=False, default="[]")    # JSON list: connectors that were working
    audits_sent = Column(Text, nullable=False, default="[]")  # JSON list: "<audit id>:<date>" already announced
    updated_at = Column(DateTime(timezone=True), nullable=True, server_default=func.now(), onupdate=func.now())
