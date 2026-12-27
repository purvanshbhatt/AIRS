from fastapi import APIRouter
from app.api import (
    scoring,
    organizations,
    assessments,
    narratives,
    reports,
    integrations,
    external,
    pilot,
    governance,
    audit_calendar,
    tech_stack,
    pilot_program,
    auditor_view,
    drift,
    reliability,
    logic_firewall,
    intelligence,
    remediations,
    verification,
    explanations,
    onboarding,
    billing,
    agent_audits,
    ai_attack_readiness,
)
from app.api.v1 import router as v1_router
from app.api.routes.sentinel import router as sentinel_router

router = APIRouter()

# Include routes
router.include_router(scoring.router, prefix="/scoring", tags=["scoring"])
router.include_router(organizations.router, prefix="/orgs", tags=["organizations"])
router.include_router(assessments.router, prefix="/assessments", tags=["assessments"])
router.include_router(narratives.router, prefix="/narratives", tags=["narratives"])
router.include_router(reports.router, prefix="/reports", tags=["reports"])
router.include_router(integrations.router, tags=["integrations"])
router.include_router(external.router, tags=["external"])
router.include_router(pilot.router, tags=["pilot"])
# v1 versioned routes (e.g. /api/v1/methodology)
router.include_router(v1_router, prefix="/v1", tags=["v1"])

# Governance expansion modules
router.include_router(governance.router, prefix="/governance", tags=["governance"])
router.include_router(audit_calendar.router, prefix="/governance", tags=["audit-calendar"])
router.include_router(tech_stack.router, prefix="/governance", tags=["tech-stack"])
router.include_router(pilot_program.router, prefix="/governance", tags=["pilot-program"])
router.include_router(auditor_view.router, prefix="/governance", tags=["auditor-view"])

# Compliance Drift & Shadow AI — staging only
router.include_router(drift.router, prefix="/governance", tags=["drift"])

# Reliability Risk Index — staging only
router.include_router(reliability.router, prefix="/governance", tags=["reliability"])

# AI attack readiness check (deterministic checklist, not part of the 0-100 score)
router.include_router(ai_attack_readiness.router, prefix="/ai-attack-readiness", tags=["ai-attack-readiness"])

# Logic Firewall (deterministic prompt-injection defense)
router.include_router(logic_firewall.router, prefix="/logic-firewall", tags=["logic-firewall"])

# Gemini intelligence packet ingestion + remediation ledger persistence
router.include_router(intelligence.router, tags=["intelligence"])

# Remediation/action tracker updates
router.include_router(remediations.router, prefix="/remediations", tags=["remediations"])

# SIEM Verification, Audit Trail, and Liability-to-ROI
router.include_router(verification.router, prefix="/verification", tags=["verification"])

# ResilAI Sentinel Module
router.include_router(sentinel_router, prefix="/sentinel", tags=["sentinel"])

# Organization-scoped: Business Language Explanations
router.include_router(explanations.router, prefix="/orgs/{org_id}/explanations", tags=["explanations"])

# Organization-scoped: Onboarding Status
router.include_router(onboarding.router, prefix="/orgs/{org_id}/onboarding", tags=["onboarding"])

# Organization-scoped: Billing, Capabilities, & Subscription Management
router.include_router(billing.router, tags=["billing"])

# Organization-scoped: 48-Hour Live AI Agent Blast-Radius Audit
router.include_router(agent_audits.router, tags=["Agent Audits"])
