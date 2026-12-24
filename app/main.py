from fastapi import FastAPI, Request, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.util import get_remote_address
from slowapi.errors import RateLimitExceeded
from app.core.config import settings, Environment, validate_deployment, DeploymentValidationError
from app.core.logging import setup_logging, event_logger
from app.core.cors import get_allowed_origins, log_cors_config
from app.core.middleware import (
    CORSErrorSafetyMiddleware,
    RequestIdMiddleware,
    SecurityHeadersMiddleware,
    global_exception_handler,
    http_exception_handler,
    validation_exception_handler,
)
from fastapi.openapi.docs import get_swagger_ui_html, get_redoc_html
from fastapi.openapi.utils import get_openapi
from fastapi import Depends, status
from fastapi.security import HTTPBasic, HTTPBasicCredentials
import secrets
from app.db.database import engine, Base
from app.api.routes.health import router as health_router
from app.api import router as api_router
from app.api.clinic.router import router as clinic_router
from app.api.public import router as public_router
from app.services.audit import register_system_auditor

import logging

logger = logging.getLogger("airs.main")

# Initialize logging first
setup_logging()

# Initialize tracing
from app.observability.tracing import setup_tracing
setup_tracing()

# ── Deployment Validation (Fail-Fast) ──
# CRITICAL: This MUST run before any other initialization.
# Crashes immediately if ENV doesn't match expected GCP project.
try:
    validate_deployment()
except DeploymentValidationError as e:
    logger.critical(f"DEPLOYMENT VALIDATION FAILED: {e}")
    raise SystemExit(1) from e

# ── Environment Guardrails ──
def _validate_environment():
    """Log environment mode and validate configuration on startup."""
    env = settings.ENV
    if env == Environment.DEMO:
        logger.warning(
            "⚠️  DEMO MODE ACTIVE — All write endpoints return 403 Forbidden. "
            "Synthetic data is frozen for investor presentations."
        )
    elif env == Environment.STAGING:
        logger.info("STAGING environment — write operations enabled")
    elif env == Environment.LOCAL:
        logger.info("LOCAL development environment")
    else:
        logger.info(f"Environment: {env}")

_validate_environment()

# ── Rate Limiter ──
def extract_real_ip(request: Request) -> str:
    x_forwarded_for = request.headers.get("X-Forwarded-For")
    if x_forwarded_for:
        return x_forwarded_for.split(",")[0].strip()
    return request.client.host if request.client else "127.0.0.1"

limiter = Limiter(key_func=extract_real_ip, default_limits=["200/minute"])

# Initialize Firebase Admin SDK (for token verification)
def init_firebase():
    """Initialize Firebase Admin SDK using Application Default Credentials."""
    try:
        import firebase_admin
        from firebase_admin import credentials
        
        # Check if already initialized
        try:
            firebase_admin.get_app()
            logger.info("Firebase Admin SDK already initialized")
            return True
        except ValueError:
            pass
        
        # Initialize with ADC (Application Default Credentials)
        # On Cloud Run, this uses the service account automatically
        # Locally, use: gcloud auth application-default login
        firebase_admin.initialize_app()
        logger.info("Firebase Admin SDK initialized with ADC")
        return True
    except ImportError:
        logger.warning("firebase-admin not installed. Token verification will use mock mode.")
        return False
    except Exception as e:
        logger.warning(f"Firebase Admin SDK initialization failed: {e}. Token verification will use mock mode.")
        return False

# Try to initialize Firebase (non-blocking - app will work with mock auth if it fails)
try:
    if settings.is_auth_required:
        init_firebase()
    else:
        logger.info("AUTH_REQUIRED=false, skipping Firebase initialization")
except Exception as e:
    logger.warning(f"Firebase initialization error (non-fatal): {e}")

# NOTE: Schema is managed by Alembic migrations (alembic upgrade head).
# In production/staging with PostgreSQL, run `alembic upgrade head` before starting.
# For SQLite (ephemeral Cloud Run filesystem), auto-create tables on startup
# since there is no persistent migration state to track.
def _auto_create_sqlite_tables():
    """Create all tables for SQLite databases (ephemeral filesystem on Cloud Run)."""
    import os
    if os.environ.get("TESTING") == "true":
        return
    if settings.DATABASE_URL.startswith("sqlite"):
        import app.models  # noqa: F401 — registers all models with Base
        Base.metadata.create_all(bind=engine)
        logger.info("SQLite auto-create: tables initialized")
        # create_all never alters an existing table. A SQLite file created
        # before this column existed (local development) gets it added here.
        from sqlalchemy import inspect as _sa_inspect, text as _sa_text
        columns = {c["name"] for c in _sa_inspect(engine).get_columns("telemetry_events")}
        if "last_seen_at" not in columns:
            with engine.begin() as conn:
                conn.execute(_sa_text("ALTER TABLE telemetry_events ADD COLUMN last_seen_at DATETIME"))
            logger.info("SQLite: added telemetry_events.last_seen_at")

_auto_create_sqlite_tables()

# ── Firestore → SQLite sync on startup ──
def _sync_firestore_on_startup():
    """Pull persistent data from Firestore into ephemeral SQLite."""
    try:
        from app.db.firestore import sync_orgs_from_firestore, sync_assessments_from_firestore
        from app.db.database import SessionLocal
        db = SessionLocal()
        try:
            org_count = sync_orgs_from_firestore(db)
            assessment_count = sync_assessments_from_firestore(db)
            if org_count or assessment_count:
                logger.info(
                    "Firestore startup sync: %d orgs restored, %d assessments restored",
                    org_count,
                    assessment_count,
                )
        finally:
            db.close()
    except Exception as e:
        logger.warning("Firestore startup sync skipped: %s", e)

_sync_firestore_on_startup()


# ── Durable mirror: connectors, telemetry, reports survive restarts ──
def _restore_durable_mirror_on_startup():
    """Restore operational tables that only exist in the in-memory SQL cache."""
    import os
    if os.environ.get("TESTING") == "true":
        return
    try:
        import app.models  # noqa: F401 — make sure every mapped class is registered
        from app.db.durable_mirror import register_durable_mirror, restore_from_mirror
        from app.db.database import SessionLocal
        db = SessionLocal()
        try:
            restore_from_mirror(db)
        finally:
            db.close()
        register_durable_mirror()
        # Upgrade credentials that older code stored unencrypted (after the
        # mirror is registered, so the encrypted value is what gets mirrored).
        from app.services.connector_manager import encrypt_plaintext_credentials
        db = SessionLocal()
        try:
            encrypt_plaintext_credentials(db)
        finally:
            db.close()
    except Exception as e:
        logger.warning("Durable mirror startup skipped: %s", e)

_restore_durable_mirror_on_startup()

# Register the system auditing trace to record all configuration mutations
register_system_auditor()

from contextlib import asynccontextmanager

@asynccontextmanager
async def lifespan(app: FastAPI):
    """Lifecycle event handler for background tasks."""
    import asyncio
    
    # --- Startup ---
    poll_task = asyncio.create_task(poll_wazuh_telemetry())
    
    from app.tasks.scheduler import scheduler
    scheduler.start()

    from app.tasks.intelligence_task import start_intelligence_scheduler
    start_intelligence_scheduler()
    
    yield
    
    # --- Shutdown ---
    scheduler.stop()
    from app.tasks.intelligence_task import stop_intelligence_scheduler
    stop_intelligence_scheduler()
    poll_task.cancel()

app = FastAPI(
    title=settings.APP_NAME,
    description="ResilAI - AI Incident Readiness Score API",
    version="1.0.0",
    debug=settings.DEBUG,
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
    lifespan=lifespan,
)

async def poll_wazuh_telemetry():
    """Background task to periodically poll Wazuh manager telemetry and update cache."""
    import asyncio
    from app.db.database import SessionLocal
    from app.models.wazuh_config import WazuhConfig
    from app.services.wazuh_client import WazuhClientFactory
    from app.models.wazuh_telemetry_cache import WazuhTelemetryCache
    from app.services.audit import record_connector_audit
    import json
    
    # Wait for the app to initialize
    await asyncio.sleep(5)
    
    while True:
        try:
            db = SessionLocal()
            try:
                configs = db.query(WazuhConfig).all()
                for cfg in configs:
                    org_id = cfg.org_id
                    client = WazuhClientFactory.get_client(org_id, db)
                    if client:
                        try:
                            status_resp = await client.get_agent_status()
                            vuln_resp = await client.get_vulnerabilities()
                            
                            cache = db.query(WazuhTelemetryCache).filter(WazuhTelemetryCache.org_id == org_id).first()
                            if not cache:
                                cache = WazuhTelemetryCache(org_id=org_id)
                                db.add(cache)
                            
                            cache.agent_status = json.dumps(status_resp.to_dict())
                            cache.vulnerabilities = json.dumps(vuln_resp.to_dict())
                            db.commit()
                            
                            record_connector_audit(
                                db=db,
                                org_id=org_id,
                                action="poll_success",
                                actor="system",
                                connector_type="wazuh",
                                status="success"
                            )
                        except Exception as poll_err:
                            logger.error(f"Failed polling telemetry for org {org_id}: {poll_err}")
                            record_connector_audit(
                                db=db,
                                org_id=org_id,
                                action="poll_failed",
                                actor="system",
                                connector_type="wazuh",
                                status="failed",
                                extra_details={"error": str(poll_err)}
                            )
            finally:
                db.close()
        except Exception as e:
            logger.error(f"Error in poll_wazuh_telemetry loop: {e}")
            
        await asyncio.sleep(60)



security = HTTPBasic()

_DEFAULT_DOCS_PASSWORD = "resilai_docs_admin"


def get_docs_username(credentials: HTTPBasicCredentials = Depends(security)):
    # In prod-like environments the docs stay hidden unless an operator set a
    # real DOCS_PASSWORD; the shipped default must never guard a live service.
    if settings.is_prod and settings.DOCS_PASSWORD == _DEFAULT_DOCS_PASSWORD:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not Found")
    correct_username = secrets.compare_digest(credentials.username, settings.DOCS_USERNAME)
    correct_password = secrets.compare_digest(credentials.password, settings.DOCS_PASSWORD)
    if not (correct_username and correct_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect username or password",
            headers={"WWW-Authenticate": "Basic"},
        )
    return credentials.username

@app.get("/docs", include_in_schema=False)
async def get_swagger_documentation(username: str = Depends(get_docs_username)):
    return get_swagger_ui_html(openapi_url="/openapi.json", title="docs")

@app.get("/redoc", include_in_schema=False)
async def get_redoc_documentation(username: str = Depends(get_docs_username)):
    return get_redoc_html(openapi_url="/openapi.json", title="docs")

@app.get("/openapi.json", include_in_schema=False)
async def openapi(username: str = Depends(get_docs_username)):
    return get_openapi(title=app.title, version=app.version, routes=app.routes)

@app.get("/debug/ip", include_in_schema=False)
async def debug_ip(request: Request):
    return {
        "x_forwarded_for": request.headers.get("X-Forwarded-For"),
        "client_host": request.client.host if request.client else None,
        "extracted_ip": extract_real_ip(request)
    }


# Attach rate limiter
# app.state.limiter = limiter
# app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
# app.add_middleware(SlowAPIMiddleware)

# Add request ID middleware (must be first to capture all requests)
app.add_middleware(RequestIdMiddleware)

# Add security response headers
app.add_middleware(SecurityHeadersMiddleware)

# Get validated CORS origins - single source of truth
# This validates scheme, hostname, and blocks wildcards in production
# Relax CORS in staging to allow local frontend testing
is_strict_cors = settings.ENV in ("prod", "demo")

cors_origins = get_allowed_origins(
    env_var="CORS_ALLOW_ORIGINS",
    default=settings.CORS_ALLOW_ORIGINS,
    is_production=is_strict_cors
)

# Log CORS configuration at startup for operator visibility
log_cors_config(cors_origins, is_production=is_strict_cors)

# Configure CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_origin_regex=r"^https://([a-zA-Z0-9\-]+\.)*(resilai\.org|web\.app|firebaseapp\.com|run\.app)$",
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"],
    allow_headers=["*"],
    expose_headers=["*"],
)

# CORS Error Safety Net — MUST be added LAST so it wraps EVERYTHING.
# Starlette processes middleware in reverse-add order, so this runs FIRST.
# Catches errors/timeouts that would otherwise strip CORS headers.
app.add_middleware(CORSErrorSafetyMiddleware, allowed_origins=cors_origins)

# Register exception handlers for consistent error format
app.add_exception_handler(Exception, global_exception_handler)
app.add_exception_handler(HTTPException, http_exception_handler)
app.add_exception_handler(RequestValidationError, validation_exception_handler)

# Include API routes
app.include_router(health_router)
app.include_router(api_router, prefix="/api", deprecated=True, include_in_schema=False)
app.include_router(clinic_router, prefix="/api/clinic")
app.include_router(public_router, prefix="/api/public", tags=["Public"])

# Internal assurance endpoints (staging-only, gated by ENV check)
from app.api.internal import router as internal_router
app.include_router(internal_router, prefix="/internal")

# ── Real-Time Telemetry WebSocket Endpoint ──
from fastapi import WebSocket, WebSocketDisconnect

@app.websocket("/ws/telemetry")
async def websocket_telemetry_endpoint(websocket: WebSocket, org_id: str | None = None):
    """Live posture updates for one organization the caller owns.

    The client's first message must be {"token": "<Firebase ID token>"}: browsers
    cannot set headers on a WebSocket, and a token in the URL would land in access logs.
    """
    import asyncio
    import json
    from fastapi.security import HTTPAuthorizationCredentials
    from app.core.auth import require_auth, require_org_access
    from app.core.websocket_manager import telemetry_ws_manager
    from app.db.database import SessionLocal

    await websocket.accept()
    try:
        first = await asyncio.wait_for(websocket.receive_text(), timeout=10)
        message = json.loads(first)
        token = message.get("token") if isinstance(message, dict) else None
        creds = HTTPAuthorizationCredentials(scheme="Bearer", credentials=token) if token else None
        user = await require_auth(creds)
        if not org_id:
            raise ValueError("org_id is required")
        db = SessionLocal()
        try:
            require_org_access(db, user, org_id)
        finally:
            db.close()
    except WebSocketDisconnect:
        return
    except Exception:
        # Same answer for a bad token, a missing org and someone else's org.
        await websocket.send_text(json.dumps({"error": "Not authorized"}))
        await websocket.close(code=1008)
        return

    resolved_org_id = org_id
    await telemetry_ws_manager.connect(resolved_org_id, websocket)

    # Send the current posture state immediately upon connection
    await telemetry_ws_manager.broadcast_org_update(resolved_org_id)

    try:
        while True:
            # Keep connection open and listen for client disconnects
            await websocket.receive_text()
    except WebSocketDisconnect:
        telemetry_ws_manager.disconnect(resolved_org_id, websocket)
    except Exception as exc:
        logger.error(f"WebSocket telemetry client error: {exc}")
        telemetry_ws_manager.disconnect(resolved_org_id, websocket)


@app.get("/")
async def root():
    """Root endpoint."""
    return {"message": f"Welcome to {settings.APP_NAME}"}

@app.get("/api/debug/build-info")
async def build_info():
    import os
    import subprocess
    git_sha = "unknown"
    try:
        git_sha = subprocess.check_output(["git", "rev-parse", "HEAD"]).decode("ascii").strip()
    except Exception:
        pass
    return {
        "git_sha": git_sha,
        "build_date": os.environ.get("BUILD_DATE", "unknown"),
        "environment": settings.ENV.value
    }


if __name__ == "__main__":
    import uvicorn
    # Use PORT from environment (Cloud Run sets this)
    uvicorn.run(
        "app.main:app",
        host="0.0.0.0",
        port=settings.PORT,
        reload=settings.DEBUG
    )
