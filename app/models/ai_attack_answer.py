"""
One organisation's answer to one control of the AI attack readiness check
(app/services/ai_attack_readiness.py).
"""

import uuid
from sqlalchemy import Column, DateTime, ForeignKey, String, UniqueConstraint
from sqlalchemy.dialects.sqlite import CHAR
from sqlalchemy.sql import func
from app.db.database import Base


class AiAttackAnswer(Base):
    __tablename__ = "ai_attack_answers"
    __table_args__ = (UniqueConstraint("org_id", "control_id", name="uq_ai_attack_answers_org_control"),)

    id = Column(CHAR(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    org_id = Column(CHAR(36), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    control_id = Column(String(40), nullable=False)
    # "yes" | "no" | "unsure" | "na"
    value = Column(String(10), nullable=False)
    answered_by = Column(String(128), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    def __repr__(self):
        return f"<AiAttackAnswer(org_id={self.org_id}, control_id={self.control_id}, value={self.value})>"
