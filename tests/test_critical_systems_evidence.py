"""
The report must not name a critical system as verified when nothing checked it.

Every report used to list "Electronic Health Records (EHR)" and "Office Network"
as verified, and "HVAC" and "Medical Devices" as assumed, for every organization.
"""
import os
from datetime import datetime, timezone

import pytest

os.environ.setdefault("TESTING", "true")
os.environ.setdefault("ENV", "local")

from app.models.connector import Connector
from app.models.organization import Organization
from app.reports.readiness_source import build_readiness_report
from app.services.clinic_engine.v2.readiness_engine import ReadinessEngine

REAL_ORG = "org-real-systems"
DEMO_ORG = "demo-systems-clinic"


def _org(db, org_id, mode):
    db.add(Organization(id=org_id, name="Systems Clinic", owner_uid="owner-1", org_mode=mode))
    db.commit()


def _operational(db, org_id):
    report, *_ = build_readiness_report(db, org_id)
    return report.business_continuity.operational_readiness


def test_real_org_without_evidence_lists_no_system(db_session):
    _org(db_session, REAL_ORG, "production")

    ops = _operational(db_session, REAL_ORG)

    assert ops.critical_systems_verified == []
    assert ops.critical_systems_assumed == []


@pytest.mark.parametrize("connector_type", ["microsoft", "veeam", "wazuh", "aws"])
def test_a_healthy_connector_alone_verifies_no_system(db_session, connector_type):
    _org(db_session, REAL_ORG, "production")
    db_session.add(Connector(
        org_id=REAL_ORG, connector_type=connector_type, display_name=connector_type,
        status="active", health_status="healthy", last_sync_at=datetime.now(timezone.utc),
        auth_method="api_key", created_by="test",
    ))
    db_session.commit()

    ops = ReadinessEngine(db_session).evaluate(REAL_ORG, []).business_continuity.operational_readiness

    assert ops.critical_systems_verified == []
    assert ops.critical_systems_assumed == []


def test_demo_org_lists_its_seeded_sample_systems_as_assumed(db_session):
    _org(db_session, DEMO_ORG, "demo")

    ops = _operational(db_session, DEMO_ORG)

    assert ops.critical_systems_verified == []
    assert ops.critical_systems_assumed == [
        "Dentrix", "Dentrix Ascend", "Dexis Imaging", "Microsoft 365", "QuickBooks", "Veeam Backup",
    ]
