"""Application configuration loaded from environment variables."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_LOCALHOST_ORIGINS = "http://localhost:3000,http://127.0.0.1:3000"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: Literal["development", "test", "staging", "production"] = "development"
    database_url: str = Field(
        default="postgresql://afterhours:afterhours_dev_pw@localhost:5432/afterhours",
        alias="DATABASE_URL",
    )
    test_database_url: str = Field(
        default="postgresql://afterhours:afterhours_dev_pw@localhost:5432/afterhours_test",
        alias="TEST_DATABASE_URL",
    )

    secret_key: str = Field(
        default="dev-only-change-me-in-production-32bytes-min",
        alias="SECRET_KEY",
    )
    # 32-byte key (base64/urlsafe-b64 or 64-char hex) for AES-256-GCM MFA secret encryption.
    # MUST be set explicitly in production; dev/test fall back to a deterministic non-prod key.
    mfa_encryption_key: str = Field(default="", alias="MFA_ENCRYPTION_KEY")
    mfa_issuer: str = Field(default="AFTERHOURS", alias="MFA_ISSUER")
    mfa_mod_ttl_hours: int = Field(default=8, alias="MFA_MOD_TTL_HOURS")
    mfa_admin_ttl_minutes: int = Field(default=15, alias="MFA_ADMIN_TTL_MINUTES")
    cookie_secure: bool = Field(default=False, alias="COOKIE_SECURE")
    session_cookie_name: str = "ah_session"
    csrf_cookie_name: str = "ah_csrf"
    session_ttl_days: int = Field(default=30, alias="SESSION_TTL_DAYS")
    email_verify_ttl_hours: int = 24
    password_reset_ttl_hours: int = 1
    idempotency_ttl_hours: int = 24

    cors_allowed_origins_raw: str = Field(
        default=DEFAULT_LOCALHOST_ORIGINS,
        alias="CORS_ALLOWED_ORIGINS",
    )
    support_resources_path: str = Field(
        default="config/support_resources.json",
        alias="SUPPORT_RESOURCES_PATH",
    )

    # Product configuration (docs/api_spec.md section 1 + flexible thread pacing)
    delivery_delay_min_minutes: int = Field(default=60, alias="DELIVERY_DELAY_MIN_MINUTES")
    delivery_delay_max_minutes: int = Field(default=120, alias="DELIVERY_DELAY_MAX_MINUTES")
    active_delivery_delay_min_minutes: int = Field(default=5, alias="ACTIVE_DELIVERY_DELAY_MIN_MINUTES")
    active_delivery_delay_max_minutes: int = Field(default=15, alias="ACTIVE_DELIVERY_DELAY_MAX_MINUTES")
    thread_max_letters: int = Field(default=6, alias="THREAD_MAX_LETTERS")
    thread_extend_step: int = Field(default=6, alias="THREAD_EXTEND_STEP")
    thread_extend_max_cap: int = Field(default=18, alias="THREAD_EXTEND_MAX_CAP")
    daily_bottle_limit: int = Field(default=1, alias="DAILY_BOTTLE_LIMIT")
    unsent_pickup_daily_limit: int = Field(default=3, alias="UNSENT_PICKUP_DAILY_LIMIT")
    night_gate_enabled: bool = Field(default=True, alias="NIGHT_GATE_ENABLED")
    night_open_hour: int = Field(default=22, alias="NIGHT_OPEN_HOUR")
    night_close_hour: int = Field(default=5, alias="NIGHT_CLOSE_HOUR")
    door_session_ttl_hours: int = Field(default=72, alias="DOOR_SESSION_TTL_HOURS")
    door_max_concurrent_sessions: int = Field(default=3, alias="DOOR_MAX_CONCURRENT_SESSIONS")
    thread_pending_ttl_days: int = Field(default=7, alias="THREAD_PENDING_TTL_DAYS")
    thread_idle_ttl_days: int = Field(default=30, alias="THREAD_IDLE_TTL_DAYS")
    similar_max: int = Field(default=3, alias="SIMILAR_MAX")
    similar_threshold: float = Field(default=0.0, alias="SIMILAR_THRESHOLD")

    # AI model & provider config read strictly from environment variables (never hardcoded)
    safety_model: str = Field(default="", alias="SAFETY_MODEL")
    embedding_provider: str = Field(default="hashing", alias="EMBEDDING_PROVIDER")
    embedding_model: str = Field(default="", alias="EMBEDDING_MODEL")
    embedding_dim: int = Field(default=1024, alias="EMBEDDING_DIM")

    # Email delivery ('noop' dev/test only; 'smtp' or 'manual' allowed in production)
    email_provider: Literal["noop", "smtp", "manual"] = Field(default="noop", alias="EMAIL_PROVIDER")
    smtp_host: str = Field(default="", alias="SMTP_HOST")
    smtp_port: int = Field(default=587, alias="SMTP_PORT")
    smtp_user: str = Field(default="", alias="SMTP_USER")
    smtp_password: str = Field(default="", alias="SMTP_PASSWORD")
    smtp_use_tls: bool = Field(default=True, alias="SMTP_USE_TLS")
    smtp_from_email: str = Field(default="no-reply@afterhours.example", alias="SMTP_FROM_EMAIL")
    app_base_url: str = Field(default="http://localhost:3000", alias="APP_BASE_URL")

    # Request size & cleanup retention
    max_request_body_bytes: int = Field(default=65536, alias="MAX_REQUEST_BODY_BYTES")
    done_jobs_ttl_days: int = Field(default=7, alias="DONE_JOBS_TTL_DAYS")
    rate_limit_retention_days: int = Field(default=2, alias="RATE_LIMIT_RETENTION_DAYS")
    revoked_session_retention_days: int = Field(default=7, alias="REVOKED_SESSION_RETENTION_DAYS")

    # Rate limits (docs/api_spec.md section 13)
    rate_limit_enabled: bool = Field(default=True, alias="RATE_LIMIT_ENABLED")

    # Closed beta registration gate: when True, POST /auth/register requires a valid invite_code.
    invite_only: bool = Field(default=False, alias="INVITE_ONLY")

    # Safety mode: 'manual_review' (closed beta, rules-only, no LLM) | 'auto' (3-layer Safety Agent).
    # MUST be explicitly set in APP_ENV=production; dev/test default to 'auto' if unset.
    safety_mode_raw: str = Field(default="", alias="SAFETY_MODE")

    # Dev-only Safety LLM stub (default False; REFUSES to boot if enabled when APP_ENV=production)
    safety_dev_stub: bool = Field(default=False, alias="SAFETY_DEV_STUB")
    # Portfolio Live-Demo quick-login toggle (default False; REFUSES to boot if enabled when APP_ENV=production)
    demo_mode: bool = Field(default=False, alias="DEMO_MODE")
    safety_sync_wait_seconds: float = Field(default=5.0, alias="SAFETY_SYNC_WAIT_SECONDS")
    safety_inline_worker: bool = Field(default=True, alias="SAFETY_INLINE_WORKER")

    @field_validator("safety_mode_raw")
    @classmethod
    def _validate_safety_mode(cls, v: str) -> str:
        cleaned = v.strip().lower()
        if cleaned not in ("", "manual_review", "auto"):
            raise ValueError("SAFETY_MODE must be 'manual_review' or 'auto'")
        return cleaned

    @property
    def safety_mode(self) -> Literal["manual_review", "auto"]:
        if self.safety_mode_raw == "manual_review":
            return "manual_review"
        if self.safety_mode_raw == "auto":
            return "auto"
        if self.app_env == "production":
            raise RuntimeError(
                "SAFETY_MODE must be explicitly set to 'manual_review' or 'auto' when APP_ENV=production."
            )
        return "auto"

    @field_validator("secret_key")
    @classmethod
    def _validate_secret_key(cls, v: str) -> str:
        if len(v) < 16:
            raise ValueError("SECRET_KEY must be at least 16 characters")
        return v

    @property
    def cors_allowed_origins(self) -> list[str]:
        origins = [o.strip() for o in self.cors_allowed_origins_raw.split(",") if o.strip()]
        return origins

    @property
    def resolved_support_resources_path(self) -> Path:
        p = Path(self.support_resources_path)
        return p if p.is_absolute() else PROJECT_ROOT / p

    @property
    def database_migrations_dir(self) -> Path:
        return PROJECT_ROOT / "database"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()

