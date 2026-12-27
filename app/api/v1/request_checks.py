"""
Suspicious-request log API ("Is this request real?").

GET  /api/v1/request-checks/{org_id}  the log, newest first
POST /api/v1/request-checks/{org_id}  add one check

The person follows fixed steps: stop, call back on a number they already had,
ask for the code word, decide. ResilAI records the answers; it never judges
whether a voice or message is genuine. A record cannot be edited or deleted,
because it is dated evidence that the call-back procedure is followed.
"""

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Literal, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import AwareDatetime, BaseModel, ConfigDict, field_validator
from sqlalchemy.orm import Session

from app.core.auth import User, require_auth, require_org_access
from app.core.demo_guard import require_writable
from app.db.database import get_db
from app.models.request_check import RequestCheck
from app.services.questionnaires.insurance_answers import parse_time

router = APIRouter(prefix="/request-checks", tags=["Suspicious requests"])

LIST_LIMIT = 200
CLOCK_SKEW = timedelta(minutes=5)


class RequestCheckInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: UUID
    channel: Literal["phone", "video", "email", "text", "in_person", "other"]
    asked_for: Literal["money", "password", "records", "other"]
    called_back: bool
    code_word: Literal["matched", "did_not_match", "not_asked"]
    decision: Literal["refused", "went_ahead"]
    checked_at: AwareDatetime

    @field_validator("checked_at")
    @classmethod
    def _not_in_the_future(cls, value: datetime) -> datetime:
        if value > datetime.now(timezone.utc) + CLOCK_SKEW:
            raise ValueError("must not be in the future")
        return value.astimezone(timezone.utc)


def _concern(check: RequestCheck) -> Optional[str]:
    if check.decision != "went_ahead":
        return None
    if not check.called_back:
        return "no_call_back"
    return "code_word_failed" if check.code_word == "did_not_match" else None


def _present(check: RequestCheck) -> Dict[str, Any]:
    return {
        "id": check.id,
        "org_id": check.org_id,
        "channel": check.channel,
        "asked_for": check.asked_for,
        "called_back": check.called_back,
        "code_word": check.code_word,
        "decision": check.decision,
        "concern": _concern(check),
        "checked_at": parse_time(check.checked_at).isoformat(),
        "recorded_at": parse_time(check.created_at).isoformat(),
    }


@router.get("/{org_id}")
def list_request_checks(
    org_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_auth),
) -> Dict[str, Any]:
    require_org_access(db, user, org_id)
    rows = (
        db.query(RequestCheck)
        .filter(RequestCheck.org_id == org_id)
        .order_by(RequestCheck.checked_at.desc(), RequestCheck.id)
        .all()
    )
    return {
        "org_id": org_id,
        "checks": [_present(row) for row in rows[:LIST_LIMIT]],
        "total": len(rows),
        "called_back": sum(1 for row in rows if row.called_back),
        "with_concern": sum(1 for row in rows if _concern(row)),
    }


@router.post("/{org_id}", status_code=status.HTTP_201_CREATED)
def add_request_check(
    org_id: str,
    payload: RequestCheckInput,
    response: Response,
    db: Session = Depends(get_db),
    user: User = Depends(require_auth),
    _: None = Depends(require_writable),
) -> Dict[str, Any]:
    """Store one check. Sending the same ``id`` again returns the stored record with 200."""
    require_org_access(db, user, org_id)
    check = db.get(RequestCheck, str(payload.id))
    if check is not None:
        if check.org_id != org_id:
            raise HTTPException(status_code=409, detail="This id is already in use. Send the check with a new id.")
        response.status_code = status.HTTP_200_OK
        return _present(check)
    check = RequestCheck(org_id=org_id, created_by=user.uid, **{**payload.model_dump(), "id": str(payload.id)})
    db.add(check)
    db.commit()
    db.refresh(check)
    return _present(check)
