"""
Billing API — Plan capabilities, subscription status, and checkout.

Endpoints:
    GET  /api/orgs/{org_id}/capabilities  — Entitlement map for frontend rendering
    GET  /api/orgs/{org_id}/billing        — Subscription details
    POST /api/orgs/{org_id}/billing/activate — Direct plan activation (staging/design-partner)
    POST /api/billing/webhook              — Stripe webhook handler
"""
from __future__ import annotations

import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.auth import User, require_auth
from app.db.database import get_db
from app.services.billing.entitlements import EntitlementService, PLAN_ENTITLEMENTS
from app.services.billing.checkout import CheckoutService
from app.services.organization import OrganizationService

logger = logging.getLogger("airs.api.billing")

router = APIRouter()


# ── Request / Response Schemas ──────────────────────────────────────

class PlanActivateRequest(BaseModel):
    plan: str = Field(..., description="Plan to activate: free, solo-it, founding-sysadmin, starter, design-partner, growth, enterprise")


class CheckoutSessionRequest(BaseModel):
    plan: str = Field(..., description="Paid plan to purchase: solo-it, founding-sysadmin, starter, design-partner, growth, enterprise")
    success_url: str = Field(..., description="Redirect URL upon successful checkout")
    cancel_url: str = Field(..., description="Redirect URL upon checkout cancellation")


# ── Capabilities ────────────────────────────────────────────────────

@router.get(
    "/orgs/{org_id}/capabilities",
    summary="Get Organization Capabilities",
    description="Returns the organization's plan, subscription status, and full entitlement map. Used by the frontend to determine what features to show.",
    responses={
        200: {"description": "Capability map"},
        401: {"description": "Authentication required"},
        404: {"description": "Organization not found"},
    },
)
async def get_capabilities(
    org_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_auth),
):
    """Return the organization's full entitlement map."""
    # Verify org ownership
    org_service = OrganizationService(db, owner_uid=user.uid if user else None)
    org = org_service.get(org_id)
    if not org:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error": {"code": "ORGANIZATION_NOT_FOUND", "message": "Organization not found."}},
        )

    from app.core.config import settings
    if user and settings.is_paywall_exempt_user(user.uid, user.email):
        from app.services.billing.entitlements import Entitlement
        return {
            "plan": "enterprise",
            "status": "exempt",
            "is_paid": False,
            "is_exempt": True,
            "exemption_type": "admin_test",
            "entitlements": {e.value: True for e in Entitlement},
        }

    svc = EntitlementService(db)
    return svc.get_capabilities(org_id)


# ── Billing Status ──────────────────────────────────────────────────

@router.get(
    "/orgs/{org_id}/billing",
    summary="Get Billing Status",
    description="Returns subscription details for the organization.",
    responses={
        200: {"description": "Billing status"},
        401: {"description": "Authentication required"},
        404: {"description": "Organization not found"},
    },
)
async def get_billing_status(
    org_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_auth),
):
    """Return subscription details for the organization."""
    org_service = OrganizationService(db, owner_uid=user.uid if user else None)
    org = org_service.get(org_id)
    if not org:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error": {"code": "ORGANIZATION_NOT_FOUND", "message": "Organization not found."}},
        )

    return {
        "organization_id": org.id,
        "organization_name": org.name,
        "plan": getattr(org, "subscription_plan", "free") or "free",
        "status": getattr(org, "subscription_status", "unpaid") or "unpaid",
        "subscription_id": getattr(org, "subscription_id", None),
        "customer_id": getattr(org, "customer_id", None),
        "current_period_end": (
            org.current_period_end.isoformat()
            if getattr(org, "current_period_end", None)
            else None
        ),
        "available_plans": list(PLAN_ENTITLEMENTS.keys()),
    }


# ── Stripe Checkout Session ─────────────────────────────────────────

@router.post(
    "/orgs/{org_id}/billing/checkout-session",
    summary="Create Stripe Checkout Session",
    description="Initializes a Stripe Checkout Session for self-serve plan subscription.",
    responses={
        200: {"description": "Checkout session initialized"},
        400: {"description": "Invalid plan or parameter"},
        401: {"description": "Authentication required"},
        404: {"description": "Organization not found"},
    },
)
async def create_checkout_session(
    org_id: str,
    body: CheckoutSessionRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_auth),
):
    """Create a Stripe checkout session for an organization."""
    org_service = OrganizationService(db, owner_uid=user.uid if user else None)
    org = org_service.get(org_id)
    if not org:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error": {"code": "ORGANIZATION_NOT_FOUND", "message": "Organization not found."}},
        )

    checkout = CheckoutService(db)
    result = await checkout.create_checkout_session(
        org_id=org_id,
        plan=body.plan,
        success_url=body.success_url,
        cancel_url=body.cancel_url,
        customer_email=user.email if user else None,
        org=org,
    )
    if not result.get("success"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"error": {"code": "CHECKOUT_FAILED", "message": result.get("error", "Failed to create checkout session")}},
        )
    return result


# ── Stripe Customer Portal ──────────────────────────────────────────

class PortalSessionRequest(BaseModel):
    return_url: str = Field(..., description="Where Stripe sends the user back after managing billing")


@router.post(
    "/orgs/{org_id}/billing/portal",
    summary="Create Stripe Customer Portal Session",
    description="Returns a Stripe-hosted portal URL for invoices, card updates, plan changes and cancellation.",
    responses={
        200: {"description": "Portal session created"},
        400: {"description": "Portal unavailable (no billing account or Stripe not configured)"},
        401: {"description": "Authentication required"},
        404: {"description": "Organization not found"},
    },
)
async def create_portal_session(
    org_id: str,
    body: PortalSessionRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_auth),
):
    """Create a Stripe billing portal session for an organization the user owns."""
    org_service = OrganizationService(db, owner_uid=user.uid if user else None)
    org = org_service.get(org_id)
    if not org:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error": {"code": "ORGANIZATION_NOT_FOUND", "message": "Organization not found."}},
        )

    checkout = CheckoutService(db)
    result = await checkout.create_portal_session(org_id=org_id, return_url=body.return_url)
    if not result.get("success"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"error": {"code": result.get("code", "PORTAL_FAILED"), "message": result.get("error", "Failed to create portal session")}},
        )
    return result


# ── Public billing configuration (no auth; drives the pricing page) ──

@router.get(
    "/billing/public-config",
    summary="Public Billing Configuration",
    description="Live founding-seat availability and trial terms for the public pricing page.",
)
async def get_public_billing_config(db: Session = Depends(get_db)):
    from app.core.config import settings

    svc = EntitlementService(db)
    try:
        seats = svc.founding_seats()
    except Exception as exc:  # pragma: no cover - defensive; pricing page must never 500
        logger.warning("Founding seat count unavailable: %s", exc)
        seats = {"total": settings.FOUNDING_SEATS_TOTAL, "claimed": 0, "remaining": settings.FOUNDING_SEATS_TOTAL, "sold_out": False}

    return {
        "founding_seats": seats,
        "trial_days": int(getattr(settings, "STRIPE_TRIAL_DAYS", 0) or 0),
        "card_required_for_trial": False,
        "automatic_tax": bool(getattr(settings, "STRIPE_AUTOMATIC_TAX", False)),
        "billing_provider": "stripe",
        "cancel_anytime": True,
    }


# ── Plan Activation (Staging / Design Partner) ──────────────────────

@router.post(
    "/orgs/{org_id}/billing/activate",
    summary="Activate Plan",
    description="Directly activate a subscription plan. Used for staging, design partners, and manual activation.",
    responses={
        200: {"description": "Plan activated"},
        400: {"description": "Invalid plan"},
        401: {"description": "Authentication required"},
        403: {"description": "Direct activation disabled in production"},
        404: {"description": "Organization not found"},
    },
)
async def activate_plan(
    org_id: str,
    body: PlanActivateRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_auth),
):
    """Directly activate a plan for the organization."""
    from app.core.config import settings, Environment
    is_prod = (settings.ENV == Environment.PROD) or (settings.ENVIRONMENT == "production")
    is_admin = bool(user and settings.is_paywall_exempt_user(user.uid, user.email))
    if is_prod and not is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error": {
                    "code": "DIRECT_ACTIVATION_DISABLED",
                    "message": "Direct plan activation is disabled in production. Use Stripe checkout.",
                }
            },
        )

    # Verify org ownership
    org_service = OrganizationService(db, owner_uid=user.uid if user else None)
    org = org_service.get(org_id)
    if not org:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error": {"code": "ORGANIZATION_NOT_FOUND", "message": "Organization not found."}},
        )

    checkout = CheckoutService(db)
    result = checkout.activate_plan_direct(org_id, body.plan, activated_by=user.uid)

    if not result.get("success"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"error": {"code": "ACTIVATION_FAILED", "message": result.get("error", "Unknown error")}},
        )

    return result


# ── Stripe Webhook ──────────────────────────────────────────────────

@router.post(
    "/billing/webhook",
    summary="Stripe Webhook",
    description="Receives Stripe webhook events to synchronize subscription state.",
    status_code=status.HTTP_200_OK,
)
async def billing_webhook(
    request: Request,
    db: Session = Depends(get_db),
):
    """Handle Stripe webhook events with signature verification."""
    from app.core.config import settings, Environment
    import json

    raw_body = await request.body()
    sig_header = request.headers.get("stripe-signature", "")
    # Unsigned events are accepted on a developer's machine only: a deployed
    # staging or demo without the secret must not let anyone activate a plan.
    if settings.STRIPE_WEBHOOK_SECRET or not settings.is_local:
        if not CheckoutService.verify_stripe_signature(
            raw_body,
            sig_header,
            settings.STRIPE_WEBHOOK_SECRET or "",
        ):
            logger.warning("Rejected Stripe webhook with invalid signature")
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid Stripe signature",
            )

    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid JSON payload",
        )

    event_type = payload.get("type", "")
    event_data = payload.get("data", {}).get("object", {})

    if not event_type:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Missing event type",
        )

    checkout = CheckoutService(db)
    result = checkout.handle_stripe_event(event_type, event_data)
    return result
