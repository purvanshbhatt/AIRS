"""
One suspicious request (a call, message or email asking for money, a password
or records) and how the organisation checked it.

Only fixed choices are stored, no free text, so nobody can type a patient's or
client's name into it. ``checked_at`` is when the person did the check,
``created_at`` is when the server received it; the app can save offline and
send later.
"""

from sqlalchemy import Boolean, Column, DateTime, String
from sqlalchemy.sql import func

from app.db.database import Base


class RequestCheck(Base):
    __tablename__ = "request_checks"

    id = Column(String(36), primary_key=True)  # made by the app, so a repeated send is recognised
    org_id = Column(String(64), nullable=False, index=True)
    channel = Column(String(20), nullable=False)
    asked_for = Column(String(20), nullable=False)
    called_back = Column(Boolean, nullable=False)
    code_word = Column(String(20), nullable=False)
    decision = Column(String(20), nullable=False)
    checked_at = Column(DateTime(timezone=True), nullable=False)
    created_by = Column(String(128), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
