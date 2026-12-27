"""Tests for the mobile executive dashboard summary."""
from app.models.ai_asset import (
    AIAsset,
    AIAssetType,
    BusinessCriticality,
    ExposureLevel,
    LifecycleStage,
)
from app.models.organization import Organization


def _asset(org_id: str, name: str, is_active: bool) -> AIAsset:
    return AIAsset(
        org_id=org_id,
        name=name,
        asset_type=AIAssetType.model,
        business_criticality=BusinessCriticality.low,
        exposure_level=ExposureLevel.internal,
        lifecycle_stage=LifecycleStage.production,
        is_active=is_active,
    )


def test_dashboard_counts_only_the_active_assets_of_the_organization(client, db_session):
    db_session.add(Organization(id="own-org", name="Own Practice", owner_uid="dev-user"))
    db_session.add(Organization(id="other-org", name="Other Practice", owner_uid="another-user"))
    db_session.add_all([
        _asset("own-org", "In use", True),
        _asset("own-org", "Removed", False),
        _asset("other-org", "Not ours", True),
    ])
    db_session.commit()

    response = client.get("/api/v1/mobile/dashboard/own-org")

    assert response.status_code == 200
    body = response.json()
    assert body["assets_count"] == 1
    assert body["status"] == "no_data"
    assert "current_score" not in body
