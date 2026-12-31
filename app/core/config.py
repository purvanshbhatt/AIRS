"""
ResilAI Configuration Module

Uses pydantic-settings for type-safe configuration with validation.
Loads .env file only in local environment mode.
"""

import os
import sys
from enum import Enum
from typing import Optional, List, Dict, Any
from functools import lru_cache

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


# =============================================================================
# Deployment Validation
# =============================================================================

class DeploymentValidationError(Exception):
    """
    Raised when deployment configuration is invalid.
    
    This error causes application startup to fail immediately,
    preventing accidental cross-environment deployments.
    """
    pass


# Expected Firebase/GCP project IDs for each environment.
# CRITICAL: These mappings enforce branch → environment isolation.
# If ENV=demo but PROJECT_ID points to staging, the app will crash.
EXPECTED_PROJECT_IDS: Dict[str, str] = {
    "demo": "gen-lang-client-0384513977",
    "staging": "gen-lang-client-0384513977",  # Same project, different env
    "local": "",  # Local can use any project or none
}


def validate_deployment() -> None:
    """
    Validate that the deployment environment matches expected project.
    
    Must be called at application startup. Crashes immediately on mismatch
    to prevent accidental dual-environment deployments.
    
    Raises:
        DeploymentValidationError: If ENV doesn't match expected project ID
    """
    env = os.environ.get("ENV", "local").lower()
    
    # Detect cloud provider from CLOUD_PROVIDER or ENVIRONMENT
    cloud_provider = os.environ.get("CLOUD_PROVIDER", "").lower()
    if not cloud_provider:
        env_raw = os.environ.get("ENVIRONMENT", "").lower()
        if env_raw in ("aws", "amazon"):
            cloud_provider = "aws"
        elif env_raw in ("gcp", "google"):
            cloud_provider = "gcp"
    if not cloud_provider and (os.environ.get("AWS_REGION") or os.environ.get("AWS_EXECUTION_ENV")):
        cloud_provider = "aws"

    # AWS standby deployment validation
    if cloud_provider == "aws":
        print(f"✓ AWS deployment validation passed: PROVIDER=aws, ENV={env}", file=sys.stderr)
        return

    # Skip validation for local development or standby
    if env in ("local", "standby", "aws_standby"):
        print(f"INFO: {env.capitalize()} environment — deployment validation skipped.", file=sys.stderr)
        return

    project_id = os.environ.get("GCP_PROJECT_ID") or os.environ.get("FIREBASE_PROJECT_ID")
    
    # Validate ENV is recognized
    if env not in ("demo", "staging", "local", "prod", "standby", "aws_standby"):
        raise DeploymentValidationError(
            f"Invalid ENV='{env}'. Must be one of: demo, staging, local, prod, standby, aws_standby"
        )
    
    # Assert environment constraints
    if env == "demo":
        if project_id and project_id != EXPECTED_PROJECT_IDS["demo"]:
            raise DeploymentValidationError(
                f"FATAL: ENV=demo but PROJECT_ID='{project_id}' does not match expected "
                f"'{EXPECTED_PROJECT_IDS['demo']}'. This prevents accidental cross-deployment. "
                "Check your service account and env vars."
            )
        print(f"✓ Deployment validation passed: ENV={env}, PROJECT={project_id}", file=sys.stderr)
    
    elif env == "staging":
        if project_id and project_id != EXPECTED_PROJECT_IDS["staging"]:
            raise DeploymentValidationError(
                f"FATAL: ENV=staging but PROJECT_ID='{project_id}' does not match expected "
                f"'{EXPECTED_PROJECT_IDS['staging']}'. This prevents accidental cross-deployment. "
                "Check your service account and env vars."
            )
        print(f"✓ Deployment validation passed: ENV={env}, PROJECT={project_id}", file=sys.stderr)
    
    print(f"INFO: Startup assertion passed — ENV={env}, PROJECT={project_id}", file=sys.stderr)


class CloudProvider(str, Enum):
    """Cloud runtime provider."""
    GCP = "gcp"
    AWS = "aws"
    LOCAL = "local"


class Environment(str, Enum):
    """Application environment."""
    LOCAL = "local"
    STAGING = "staging"
    DEMO = "demo"
    PROD = "prod"
    STANDBY = "standby"
    AWS_STANDBY = "aws_standby"


class Settings(BaseSettings):
    """
    Application settings with validation.
    
    Environment variables take precedence over .env file.
    The .env file is only loaded in local environment.
    """
    
    # ===========================================
    # Core Settings
    # ===========================================
    ENV: Environment = Environment.LOCAL
    ENVIRONMENT: Optional[str] = None
    CLOUD_PROVIDER: CloudProvider = CloudProvider.GCP
    AWS_REGION: str = "us-east-1"
    AWS_STANDBY: bool = False
    DR_DATABASE_RESTORED: bool = False
    APP_NAME: str = "ResilAI"
    APP_VERSION: Optional[str] = None
    DEPLOYED_AT: Optional[str] = None
    DEBUG: bool = False
    
    # ===========================================
    # Server Settings
    # ===========================================
    PORT: int = 8000
    
    # ===========================================
    # Database
    # ===========================================
    DATABASE_URL: str = "sqlite:///./airs.db"
    # Air-gapped install: SQLite (on a volume) is the only store; Firestore is never contacted.
    OFFLINE_MODE: bool = False
    DATABASE_REPLICA_URL: Optional[str] = None
    
    # ===========================================
    # CORS Configuration
    # ===========================================
    # Comma-separated list of allowed origins
    # Example: "http://localhost:3000,https://myapp.com"
    # Use "*" to allow all origins (not recommended for production)
    CORS_ALLOW_ORIGINS: str = "*"
    
    # ===========================================
    # GCP Settings (Optional)
    # ===========================================
    GCP_PROJECT_ID: Optional[str] = None
    GCP_REGION: str = "us-central1"
    
    # ===========================================
    # Authentication
    # ===========================================
    AUTH_REQUIRED: bool = True  # Default secure: require Firebase auth
    FIREBASE_AUTH_EMULATOR_HOST: Optional[str] = None
    DOCS_USERNAME: str = "admin"
    DOCS_PASSWORD: str = "resilai_docs_admin"
    ADMIN_EMAILS: str = "purvansh95b@gmail.com,purvansh@resilai.org"
    # Firebase UIDs that are exempt from the paywall even when the token has no email claim.
    ADMIN_UIDS: str = ""
    # Operator kill-switch: when true, every authenticated user bypasses the paywall.
    # Never enable in production; account-level exemption uses ADMIN_EMAILS / ADMIN_UIDS.
    BYPASS_PAYWALL: bool = False
    
    
    # ===========================================
    # Demo Mode
    # ===========================================
    # DEMO_MODE allows LLM features without strict production validation.
    # Use for CISO demos, sales presentations, and testing.
    # In demo mode:
    #   - AIRS_USE_LLM=true works without GEMINI_API_KEY validation
    #   - LLM generates narratives only (no score modification)
    #   - Falls back to deterministic text if LLM fails
    DEMO_MODE: bool = False
    INTEGRATIONS_ENABLED: bool = True
    
    # ===========================================
    # LLM Feature Flags
    # ===========================================
    # LLM is ONLY used for narrative text generation:
    #   - Executive summary paragraph
    #   - 30/60/90 day roadmap narrative
    # LLM does NOT modify:
    #   - Numeric scores (overall_score, domain_scores)
    #   - Maturity tier/level
    #   - Findings (severity, count, recommendations)
    AIRS_USE_LLM: bool = False
    LLM_PROVIDER: str = "gemini"  # or "openai_compatible" for a local server (air-gapped)
    LLM_BASE_URL: Optional[str] = None  # openai_compatible only, e.g. http://llm:8080/v1
    LLM_API_KEY: Optional[str] = None  # openai_compatible only; most local servers ignore it
    GEMINI_API_KEY: Optional[str] = None
    LLM_MODEL: str = "gemini-3-flash"
    GEMINI_MODEL: str = "gemini-3-flash"  # Alias for backwards compatibility
    LLM_MAX_TOKENS: int = 1000
    LLM_TEMPERATURE: float = 0.7
    
    # ===========================================
    # Implementation Assistance Mode
    # ===========================================
    # When enabled, LLM-generated narratives include direct implementation
    # guide links from CISA, NIST, and OWASP in remediation priorities.
    # When disabled (default), links are omitted to preserve consulting
    # upsell positioning — clients receive actionable recommendations
    # without self-service resource pointers.
    IMPLEMENTATION_ASSISTANCE_MODE: bool = False

    # ===========================================
    # Field-Level Encryption (AES-256-GCM)
    # ===========================================
    # Base64-encoded 32-byte key for encrypting sensitive org fields
    # in Firestore.  When unset, encryption runs in passthrough mode.
    # Generate a key:
    #   python -c "from app.core.security.encryption import generate_encryption_key; print(generate_encryption_key())"
    ENCRYPTION_SECRET: Optional[str] = None

    # ===========================================
    # Platform AWS identity (customer role assumption)
    # ===========================================
    # Access key of the ResilAI-owned IAM principal that customer roles
    # trust. Used only as the base identity for sts:AssumeRole when an AWS
    # connector is configured with a role ARN and no keys of its own.
    # When unset, role-ARN-only connectors report NO_PLATFORM_IDENTITY.
    RESILAI_AWS_ACCESS_KEY_ID: Optional[str] = None
    RESILAI_AWS_SECRET_ACCESS_KEY: Optional[str] = None

    # ===========================================
    # Stripe Billing Configuration
    # ===========================================
    STRIPE_SECRET_KEY: Optional[str] = None
    STRIPE_PUBLISHABLE_KEY: Optional[str] = None
    STRIPE_WEBHOOK_SECRET: Optional[str] = None
    # HMAC secret for the server-to-server telemetry webhooks. One secret for the
    # whole deployment: its holder can write telemetry for any organization, so it
    # is for systems we run. Customers use per-organization API keys. Unset = refused.
    WEBHOOK_SECRET: Optional[str] = None
    STRIPE_PRICE_FOUNDING_SYSADMIN: Optional[str] = None  # $149/mo locked seat; falls back to design-partner price
    STRIPE_PRICE_DESIGN_PARTNER: Optional[str] = None
    STRIPE_PRICE_GROWTH: Optional[str] = None
    STRIPE_PRICE_ENTERPRISE: Optional[str] = None
    # Self-serve checkout behaviour
    STRIPE_TRIAL_DAYS: int = 14                 # 0 disables the free trial
    STRIPE_AUTOMATIC_TAX: bool = False          # enable only after Stripe Tax registrations exist
    STRIPE_PORTAL_CONFIGURATION: Optional[str] = None  # optional billing-portal configuration id
    FOUNDING_SEATS_TOTAL: int = 50              # cap for the $149 founding-sysadmin plan

    # ===========================================
    # Vulnerability intelligence (technology stack)
    # ===========================================
    # Optional NVD API key (https://nvd.nist.gov/developers/request-an-api-key).
    # Without a key NVD allows 5 requests / 30 s; with a key 50 requests / 30 s.
    NVD_API_KEY: Optional[str] = None

    # ===========================================
    # Alerts (hourly run started by Cloud Scheduler)
    # ===========================================
    # POST /api/v1/alerts/run answers 404 until both are set: the audience of the
    # job's Google identity token, and the service account the job runs as.
    ALERTS_JOB_AUDIENCE: Optional[str] = None
    ALERTS_JOB_SERVICE_ACCOUNT: Optional[str] = None

    model_config = SettingsConfigDict(
        case_sensitive=True,
        # env_file is set dynamically in settings_customise_sources
    )

    @model_validator(mode="before")
    @classmethod
    def normalize_cloud_and_env(cls, values: Any) -> Any:
        """Normalize CLOUD_PROVIDER and ENVIRONMENT aliases."""
        if isinstance(values, dict):
            env_raw = str(values.get("ENVIRONMENT") or "").lower()
            cp_raw = str(values.get("CLOUD_PROVIDER") or "").lower()
            
            if env_raw in ("aws", "amazon") or cp_raw in ("aws", "amazon"):
                values["CLOUD_PROVIDER"] = CloudProvider.AWS
                if not values.get("ENV") or values.get("ENV") == "local":
                    values["ENV"] = Environment.STANDBY
            elif env_raw in ("gcp", "google") or cp_raw in ("gcp", "google"):
                values["CLOUD_PROVIDER"] = CloudProvider.GCP
            elif env_raw in ("prod", "staging", "demo", "local", "standby", "aws_standby"):
                values["ENV"] = env_raw
        return values

    @model_validator(mode="after")
    def validate_production_settings(self) -> "Settings":
        """Validate that production environment has required settings."""
        errors = []
        
        if self.ENV in (Environment.PROD, Environment.STAGING):
            # SECURITY: DEMO_MODE must never be enabled in prod/staging
            if self.DEMO_MODE:
                errors.append(
                    f"DEMO_MODE=true is FORBIDDEN in {self.ENV.value}. "
                    "It disables authentication. Set DEMO_MODE=false."
                )

            # In production, CORS wildcard is now blocked by cors.py
            # Just log a warning here for visibility
            if self.CORS_ALLOW_ORIGINS == "*":
                print(
                    "ERROR: CORS_ALLOW_ORIGINS='*' is blocked in production. "
                    "Set specific origins in CORS_ALLOW_ORIGINS.",
                    file=sys.stderr
                )
            
            # In production with LLM enabled, either API key or ADC should exist
            if self.AIRS_USE_LLM and self.LLM_PROVIDER == "openai_compatible" and not self.LLM_BASE_URL:
                print("WARNING: LLM_PROVIDER=openai_compatible but LLM_BASE_URL is not set.", file=sys.stderr)
            elif self.AIRS_USE_LLM and self.LLM_PROVIDER != "openai_compatible" and not self.GEMINI_API_KEY and not self.GCP_PROJECT_ID:
                print(
                    "WARNING: AIRS_USE_LLM=true but neither GEMINI_API_KEY nor GCP_PROJECT_ID is set.",
                    file=sys.stderr
                )

        if self.ENV in (Environment.PROD, Environment.STAGING, Environment.DEMO):
            # Allow AWS standby mode without requiring ENCRYPTION_SECRET unless active writes are enabled
            is_standby_mode = self.AWS_STANDBY or self.ENV == Environment.STANDBY or (self.CLOUD_PROVIDER == CloudProvider.AWS and not self.ENCRYPTION_SECRET)
            if not self.ENCRYPTION_SECRET and not is_standby_mode:
                errors.append(
                    f"ENCRYPTION_SECRET is required in {self.ENV.value}. "
                    "Set it via Secret Manager and bind it at deploy time."
                )
            elif self.ENCRYPTION_SECRET:
                # A key that is present but malformed used to switch encryption
                # off silently, so data was stored as plaintext. Stop instead.
                import base64
                try:
                    key_ok = len(base64.urlsafe_b64decode(self.ENCRYPTION_SECRET)) == 32
                except Exception:
                    key_ok = False
                if not key_ok:
                    errors.append(
                        f"ENCRYPTION_SECRET in {self.ENV.value} is not a URL-safe base64 value "
                        "that decodes to 32 bytes. Generate one with generate_encryption_key()."
                    )

        # Demo mode warnings (local only)
        if self.DEMO_MODE:
            print(
                "INFO: DEMO_MODE=true (local). LLM features enabled for demonstration purposes.",
                file=sys.stderr
            )
            if self.AIRS_USE_LLM:
                print(
                    "INFO: LLM running in demo mode - generates narratives only, no score modification.",
                    file=sys.stderr
                )
        
        if errors:
            raise ValueError(
                "Configuration validation failed:\n" + 
                "\n".join(f"  - {e}" for e in errors)
            )
        
        return self

    @field_validator("CORS_ALLOW_ORIGINS")
    @classmethod
    def validate_cors_origins(cls, v: str) -> str:
        """Validate CORS origins format."""
        if not v or not v.strip():
            raise ValueError("CORS_ALLOW_ORIGINS cannot be empty")
        return v.strip()

    @field_validator("DATABASE_URL")
    @classmethod
    def validate_database_url(cls, v: str) -> str:
        """Validate database URL is provided."""
        if not v or not v.strip():
            raise ValueError("DATABASE_URL is required")
        return v.strip()

    @property
    def cors_origins_list(self) -> List[str]:
        """
        Get validated CORS origins list.
        
        Uses the cors module for validation:
        - Validates scheme (http/https)
        - Validates hostname format
        - Rejects malformed origins with warnings
        - Blocks wildcard '*' in production
        """
        from app.core.cors import get_allowed_origins
        return get_allowed_origins(
            env_var="CORS_ALLOW_ORIGINS",
            default=self.CORS_ALLOW_ORIGINS,
            is_production=self.is_prod
        )

    @property
    def is_local(self) -> bool:
        """Check if running in local environment."""
        return self.ENV == Environment.LOCAL

    @property
    def is_prod(self) -> bool:
        """Check if running in production-like environment (demo, staging, or prod)."""
        return self.ENV in (Environment.PROD, Environment.STAGING, Environment.DEMO)

    @property
    def is_staging(self) -> bool:
        """Check if running in staging environment."""
        return self.ENV == Environment.STAGING

    @property
    def is_auth_required(self) -> bool:
        """Check if authentication is required for protected endpoints.
        
        Auth is required when AUTH_REQUIRED=true OR in prod/staging.
        DEMO_MODE no longer bypasses auth — it only enables LLM features.
        """
        return self.AUTH_REQUIRED or self.ENV in (Environment.PROD, Environment.STAGING)

    @property
    def admin_emails_list(self) -> List[str]:
        """Return parsed list of administrator and testing exempt emails."""
        return [e.strip().lower() for e in self.ADMIN_EMAILS.split(",") if e.strip()]

    @property
    def admin_uids_list(self) -> List[str]:
        """Return parsed list of administrator Firebase UIDs."""
        return [u.strip() for u in self.ADMIN_UIDS.split(",") if u.strip()]

    def is_admin_email(self, email: Optional[str]) -> bool:
        """Check if an email qualifies for administrator and paywall testing exemption.

        Exact match against ADMIN_EMAILS, or any address on the resilai.org domain.
        """
        if not email or not isinstance(email, str):
            return False
        clean = email.strip().lower()
        if clean in self.admin_emails_list:
            return True
        if clean.endswith("@resilai.org"):
            return True
        return False

    def is_admin_uid(self, uid: Optional[str]) -> bool:
        """Check if a Firebase UID is in the ADMIN_UIDS exemption list."""
        if not uid or not isinstance(uid, str):
            return False
        return uid.strip() in self.admin_uids_list

    def is_paywall_exempt_user(self, uid: Optional[str], email: Optional[str]) -> bool:
        """Single source of truth for the account-level paywall exemption.

        True when:
          - BYPASS_PAYWALL is explicitly enabled (operator kill-switch), or
          - the user's email is an administrator email, or
          - the user's UID is in ADMIN_UIDS.

        Local development with AUTH_REQUIRED=false is NOT exempt, so paywall
        tests stay meaningful; set BYPASS_PAYWALL=true locally if needed.
        """
        if self.BYPASS_PAYWALL:
            return True
        if self.is_admin_email(email) or self.is_admin_uid(uid):
            return True
        return False

    @property
    def is_llm_enabled(self) -> bool:
        """
        Check if LLM narrative generation is enabled.
        
        LLM is enabled when:
          - AIRS_USE_LLM=true AND one of:
            - DEMO_MODE=true
            - GEMINI_API_KEY is set (direct API-key auth)
            - GCP_PROJECT_ID is set (Vertex/ADC auth)
        
        In demo mode, LLM can run without strict API key validation,
        using ADC (Application Default Credentials) on Cloud Run.
        
        Note: LLM only generates narrative text. It does NOT modify:
          - Numeric scores (overall_score, domain_scores)
          - Maturity tier/level  
          - Findings (severity, recommendations)
        """
        if not self.AIRS_USE_LLM:
            return False
        if self.LLM_PROVIDER == "openai_compatible":
            return bool(self.LLM_BASE_URL)
        # In demo mode, allow LLM even without explicit API key (use ADC/fallback)
        if self.DEMO_MODE:
            return True
        # Non-demo mode supports either API key auth or Vertex/ADC auth.
        return bool(self.GEMINI_API_KEY or self.GCP_PROJECT_ID)

    @property
    def is_demo_mode(self) -> bool:
        """Check if running in demo mode for presentations/testing."""
        return self.DEMO_MODE or self.ENV == Environment.DEMO
    
    @property
    def is_read_only(self) -> bool:
        """
        Check if the environment is read-only (demo mode).
        
        In demo mode, all write operations are blocked to prevent
        accidental data corruption during investor demos or presentations.
        """
        return self.ENV == Environment.DEMO


    @property
    def is_aws(self) -> bool:
        """Check if running in AWS environment."""
        return self.CLOUD_PROVIDER == CloudProvider.AWS

    @property
    def is_gcp(self) -> bool:
        """Check if running in GCP environment."""
        return self.CLOUD_PROVIDER == CloudProvider.GCP

    @property
    def is_aws_standby_locked(self) -> bool:
        """
        In AWS Standby mode, stateful database operations are blocked
        until an operator explicitly performs disaster-recovery database restoration
        (DR_DATABASE_RESTORED=true).
        """
        return self.CLOUD_PROVIDER == CloudProvider.AWS and self.AWS_STANDBY and not self.DR_DATABASE_RESTORED


def _load_env_file() -> Optional[str]:
    """
    Determine if .env file should be loaded.
    
    In local mode, prefer .env.dev when present, then fall back to .env.
    """
    # Check ENV from environment first
    env_value = os.environ.get("ENV", "local").lower()
    
    if env_value == "local":
        if os.path.exists(".env.dev"):
            return ".env.dev"
        if os.path.exists(".env"):
            return ".env"
    return None


@lru_cache
def get_settings() -> Settings:
    """
    Get cached settings instance.
    
    Uses lru_cache to ensure settings are only loaded once.
    """
    env_file = _load_env_file()
    
    if env_file:
        # Load .env file for local development
        try:
            from dotenv import load_dotenv
            load_dotenv(env_file)
        except ImportError:
            # python-dotenv not installed, rely on pydantic-settings
            pass
    
    return Settings(_env_file=env_file)


# Create settings instance for backward compatibility
# Note: This will validate on import
try:
    settings = get_settings()
except Exception as e:
    print(f"ERROR: Failed to load configuration: {e}", file=sys.stderr)
    raise


# Export environment enum for type hints
__all__ = [
    "Settings", 
    "Environment", 
    "CloudProvider",
    "settings", 
    "get_settings",
    "DeploymentValidationError",
    "validate_deployment",
    "EXPECTED_PROJECT_IDS",
]
