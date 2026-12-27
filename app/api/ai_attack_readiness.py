"""
AI attack readiness check API.

GET  /api/ai-attack-readiness/{org_id}  the checklist, saved answers and result
PUT  /api/ai-attack-readiness/{org_id}  save answers {"answers": {control_id: value}}

Plain `def` routes: FastAPI runs them in a thread, so the synchronous database
calls do not block the event loop.
"""

from typing import Dict

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.auth import User, require_auth, require_org_access
from app.core.demo_guard import require_writable
from app.db.database import get_db
from app.models.ai_attack_answer import AiAttackAnswer
from app.reports.readiness_source import is_demo_org
from app.services.ai_attack_readiness import CONTROLS_BY_ID, evaluate, normalise_answer

router = APIRouter()

# The demo workspace shows a realistic half-done checklist and cannot be edited.
DEMO_ANSWERS = {
    "ai_payment_callback": "no",
    "ai_code_word": "no",
    "ai_phishing_resistant_mfa": "yes",
    "ai_assistant_access": "unsure",
    "ai_agent_approval": "na",
    "ai_addons_approved": "no",
    "ai_cli_guardrails": "na",
    "ai_phi_baa": "no",
    "ai_scam_training": "yes",
}

HEALTHCARE_INDUSTRIES = {"healthcare", "health", "clinic", "medical", "dental"}


class AnswersUpdate(BaseModel):
    answers: Dict[str, str] = Field(default_factory=dict, description="control_id -> yes | no | unsure | na")


def _handles_patient_data(org) -> bool:
    return bool(
        getattr(org, "processes_phi", False)
        or getattr(org, "clinic_type", None)
        or (getattr(org, "industry", None) or "").lower() in HEALTHCARE_INDUSTRIES
    )


def _saved_answers(db: Session, org_id: str) -> Dict[str, str]:
    rows = db.query(AiAttackAnswer).filter(AiAttackAnswer.org_id == org_id).all()
    return {row.control_id: row.value for row in rows}


@router.get("/{org_id}")
def get_ai_attack_readiness(org_id: str, db: Session = Depends(get_db), user: User = Depends(require_auth)):
    if is_demo_org(db, org_id):
        return {**evaluate(DEMO_ANSWERS, handles_patient_data=True), "demo": True}
    org = require_org_access(db, user, org_id)
    return {**evaluate(_saved_answers(db, org_id), _handles_patient_data(org)), "demo": False}


@router.put("/{org_id}")
def save_ai_attack_answers(
    org_id: str,
    payload: AnswersUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(require_auth),
    _: None = Depends(require_writable),
):
    if is_demo_org(db, org_id):
        raise HTTPException(status_code=403, detail="The demo workspace cannot be changed.")
    org = require_org_access(db, user, org_id)

    unknown = sorted(k for k in payload.answers if k not in CONTROLS_BY_ID)
    invalid = sorted(k for k, v in payload.answers.items() if k in CONTROLS_BY_ID and normalise_answer(k, v) is None)
    if unknown or invalid:
        raise HTTPException(status_code=422, detail={"unknown_controls": unknown, "invalid_answers": invalid})

    existing = {row.control_id: row for row in db.query(AiAttackAnswer).filter(AiAttackAnswer.org_id == org_id).all()}
    answered_by = user.uid if user else None
    for control_id, raw in payload.answers.items():
        value = normalise_answer(control_id, raw)
        row = existing.get(control_id)
        if row:
            row.value = value
            row.answered_by = answered_by
        else:
            db.add(AiAttackAnswer(org_id=org_id, control_id=control_id, value=value, answered_by=answered_by))
    db.commit()
    return {**evaluate(_saved_answers(db, org_id), _handles_patient_data(org)), "demo": False}
