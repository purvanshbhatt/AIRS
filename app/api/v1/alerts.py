"""
Alerts API.

PUT    /api/v1/alerts/{org_id}/devices              register this phone
DELETE /api/v1/alerts/{org_id}/devices/{device_id}  stop alerts on this phone (sign-out)
POST   /api/v1/alerts/run                           hourly run, Cloud Scheduler only

The run refreshes the connected systems inside the request on purpose: the
service sleeps between requests, so background work is not reliable.
"""

import hashlib
import os
import tempfile
from typing import Any, Dict

from fastapi import APIRouter, Depends, Header, HTTPException, status
from fastapi.concurrency import run_in_threadpool
from google.auth.exceptions import GoogleAuthError
from google.auth.transport.requests import Request as GoogleRequest
from google.oauth2 import id_token
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.auth import User, require_auth, require_org_access
from app.core.config import settings
from app.core.demo_guard import require_writable
from app.db.database import get_db
from app.models.alert import AlertDevice
from app.services.alerts import check_all
from app.tasks.scheduler import TaskScheduler, scheduler

router = APIRouter(prefix="/alerts", tags=["Alerts"])


class DeviceInput(BaseModel):
    token: str = Field(..., max_length=4096, pattern=r"^\S+$", description="Firebase Cloud Messaging token")


@router.put("/{org_id}/devices")
def register_device(
    org_id: str,
    payload: DeviceInput,
    db: Session = Depends(get_db),
    user: User = Depends(require_auth),
    _: None = Depends(require_writable),
) -> Dict[str, str]:
    require_org_access(db, user, org_id)
    device_id = hashlib.sha256(payload.token.encode()).hexdigest()
    device = db.get(AlertDevice, device_id)
    if device is None:
        device = AlertDevice(id=device_id, token=payload.token)
        db.add(device)
    device.org_id = org_id
    device.user_uid = user.uid
    db.commit()
    return {"id": device_id, "org_id": org_id}


@router.delete("/{org_id}/devices/{device_id}")
def remove_device(
    org_id: str,
    device_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_auth),
    _: None = Depends(require_writable),
) -> Dict[str, str]:
    require_org_access(db, user, org_id)
    device = db.query(AlertDevice).filter(AlertDevice.id == device_id, AlertDevice.org_id == org_id).first()
    if device is None:
        raise HTTPException(status_code=404, detail="Phone not found")
    db.delete(device)
    db.commit()
    return {"status": "deleted", "id": device_id}


def _require_scheduler(authorization: str) -> None:
    """Only the scheduled job's own Google account may start a run. Not configured means closed."""
    if not (settings.ALERTS_JOB_AUDIENCE and settings.ALERTS_JOB_SERVICE_ACCOUNT):
        raise HTTPException(status_code=404, detail="Not Found")
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required")
    try:
        claims = id_token.verify_oauth2_token(token, GoogleRequest(), settings.ALERTS_JOB_AUDIENCE)
    except (ValueError, GoogleAuthError):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")
    if claims.get("email") != settings.ALERTS_JOB_SERVICE_ACCOUNT or claims.get("email_verified") is not True:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not allowed")


@router.post("/run", include_in_schema=False)
async def run_alerts(authorization: str = Header(""), db: Session = Depends(get_db)) -> Dict[str, Any]:
    await run_in_threadpool(_require_scheduler, authorization)
    # The API runs several workers: the same file lock the scheduler uses keeps two runs from overlapping.
    guard = TaskScheduler(lock_path=os.path.join(tempfile.gettempdir(), "resilai-alerts.lock"))
    if not guard._acquire_leadership():
        return {"status": "already_running"}
    try:
        # shortcut: one request syncs every organisation in turn; split per organisation when a run nears the timeout.
        await scheduler._sync_connectors()
        return {"status": "done", **await run_in_threadpool(check_all, db)}
    finally:
        guard._release_leadership()
