"""
Alerts: tell the owner's phone when something changed since the last run.

Three triggers: the verdict changed, a system that was working stopped
reporting, or an audit is 14 days away or less. One run sends an organisation
at most one push, so a single outage is never announced twice.
"""
from __future__ import annotations

import json
import logging
from typing import Dict, List, Optional, Set

from firebase_admin import messaging
from sqlalchemy.orm import Session

from app.models.alert import AlertDevice, AlertState
from app.models.audit_calendar import AuditCalendarEntry
from app.models.connector import Connector, ConnectorStatus
from app.models.organization import Organization
from app.reports.readiness_source import build_readiness_report
from app.services.governance.audit_calendar import days_until

logger = logging.getLogger("airs.alerts")

AUDIT_NOTICE_DAYS = 14
ANDROID_CHANNEL = "safety_alerts"

# Anyone can read a lock screen: never name a person, organisation, system or finding.
TEXTS = {
    "critical_risk": ("Something needs fixing today", "Open ResilAI to see what to do first."),
    "action_needed": ("Something needs your attention", "Open ResilAI to see what to do first."),
    "system_silent": ("A connected system stopped reporting", "Open ResilAI to see which one and what to do."),
    "unknown": ("We cannot confirm your status", "Some checks have no recent information. Open ResilAI to see why."),
    "safe_to_open": ("Your checks are passing", "Open ResilAI to see the details."),
    "audit_soon": ("An audit is two weeks away or less", "Open ResilAI to see the date and what to prepare."),
}


def next_alert(previous: Optional[AlertState], verdict: str, failing: Set[str], new_audits: Set[str]) -> Optional[str]:
    """The one thing worth saying now, most urgent first; None when nothing changed."""
    changed = previous is not None and previous.verdict != verdict
    if changed and verdict in ("critical_risk", "action_needed"):
        return verdict
    # shortcut: a connection that fails and recovers every hour alerts every time; require two failed runs if it annoys.
    if previous is not None and failing & set(json.loads(previous.reporting)):
        return "system_silent"
    if changed:
        return verdict
    return "audit_soon" if new_audits else None


def _send(db: Session, devices: List[AlertDevice], kind: str, org_id: str) -> bool:
    """Push to every phone. False when a phone should still get it but nothing was delivered."""
    title, body = TEXTS[kind]
    result = messaging.send_each([
        messaging.Message(
            token=device.token,
            notification=messaging.Notification(title=title, body=body),
            data={"type": kind, "org_id": org_id},
            android=messaging.AndroidConfig(
                priority="high", notification=messaging.AndroidNotification(channel_id=ANDROID_CHANNEL)
            ),
        )
        for device in devices
    ])
    delivered = undelivered = 0
    for device, response in zip(devices, result.responses):
        if response.success:
            delivered += 1
        elif isinstance(response.exception, (messaging.UnregisteredError, messaging.SenderIdMismatchError)):
            db.delete(device)  # the app was removed from this phone
        else:
            undelivered += 1
            logger.warning("Alert not delivered to a phone of org %s: %s", org_id, type(response.exception).__name__)
    return delivered > 0 or undelivered == 0


def check_org(db: Session, org: Organization) -> Optional[str]:
    """Compare now with the last run, send at most one push, remember now. Returns what was sent."""
    devices = db.query(AlertDevice).filter(AlertDevice.org_id == org.id, AlertDevice.user_uid == org.owner_uid).all()
    if not devices:
        return None

    verdict = build_readiness_report(db, org.id)[0].status.value
    status_of = {row.id: row.status for row in db.query(Connector).filter(Connector.org_id == org.id)}
    failing = {cid for cid, status in status_of.items() if status == ConnectorStatus.error.value}
    audits = {
        f"{audit.id}:{audit.audit_date.date()}"
        for audit in db.query(AuditCalendarEntry).filter(AuditCalendarEntry.org_id == org.id)
        if 0 <= days_until(audit.audit_date) <= AUDIT_NOTICE_DAYS
    }
    state = db.get(AlertState, org.id)
    already_sent = set(json.loads(state.audits_sent)) if state else set()
    was_reporting = set(json.loads(state.reporting)) if state else set()

    kind = next_alert(state, verdict, failing, audits - already_sent)
    if kind and not _send(db, devices, kind, org.id):
        db.commit()
        return None  # keep the old state, so the next run tries again

    if state is None:
        state = AlertState(org_id=org.id)
        db.add(state)
    state.verdict = verdict
    state.reporting = json.dumps(sorted(
        cid for cid, status in status_of.items()
        if status == ConnectorStatus.active.value
        or (status == ConnectorStatus.syncing.value and cid in was_reporting)
    ))
    state.audits_sent = json.dumps(sorted(audits if kind == "audit_soon" else audits & already_sent))
    db.commit()
    return kind


def check_all(db: Session) -> Dict[str, int]:
    """Check every organisation that has a phone. One failure never stops the others."""
    totals = {"checked": 0, "sent": 0, "failed": 0}
    org_ids = [row[0] for row in db.query(AlertDevice.org_id).distinct()]
    for org_id in org_ids:
        try:
            org = db.get(Organization, org_id)
            if org is None:
                continue
            totals["checked"] += 1
            totals["sent"] += 1 if check_org(db, org) else 0
        except Exception as exc:
            db.rollback()
            totals["failed"] += 1
            logger.error("Alert check failed for org %s: %s", org_id, exc, exc_info=True)
    return totals
