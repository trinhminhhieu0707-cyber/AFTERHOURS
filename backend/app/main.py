"""AFTERHOURS FastAPI application factory."""
from __future__ import annotations

from contextlib import asynccontextmanager
import logging
from uuid import uuid4

from fastapi import APIRouter, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.utils import get_openapi
from fastapi.responses import JSONResponse

from app.ai.safety.safety_agent import LLMClient
from app.ai.similarity.embedding_providers import EmbeddingProvider
from app.config import Settings, get_settings
from app.core.clock import Clock, SystemClock
from app.core.email import EmailSender, build_email_sender
from app.core.embedding_service import EmbeddingService, build_embedding_provider
from app.core.errors import register_exception_handlers
from app.core.mfa import resolve_mfa_key
from app.core.policy import PolicyService
from app.core.rate_limit import RateLimiter
from app.core.safety_service import SafetyService, build_default_llm_client
from app.db.pool import Database
from app.routers import (
    admin,
    auth,
    flagship,
    mfa,
    moderation,
    posts,
    profiles,
    reports,
    rituals,
    similarity,
    threads,
)
from app.schemas.common import ErrorCode, ErrorDetail, ErrorResponse
from app.worker import JobWorker


logger = logging.getLogger("afterhours.app")


def create_app(
    settings: Settings | None = None,
    *,
    email_sender: EmailSender | None = None,
    llm_client: LLMClient | None = None,
    safety_model_name: str | None = None,
    embedding_provider: EmbeddingProvider | None = None,
    clock: Clock | None = None,
) -> FastAPI:
    cfg = settings or get_settings()
    if cfg.app_env == "production":
        if not cfg.safety_mode_raw:
            raise RuntimeError(
                "SAFETY_MODE must be explicitly set to 'manual_review' or 'auto' when APP_ENV=production."
            )
        if cfg.safety_dev_stub:
            raise RuntimeError("SAFETY_DEV_STUB must NEVER be enabled when APP_ENV=production.")
        if cfg.demo_mode:
            raise RuntimeError("DEMO_MODE must NEVER be enabled when APP_ENV=production.")
        if not cfg.cookie_secure:
            raise RuntimeError("COOKIE_SECURE must be true when APP_ENV=production.")
        if cfg.secret_key.startswith("dev-only-"):
            raise RuntimeError("SECRET_KEY must be changed from dev default in production.")
        if "*" in cfg.cors_allowed_origins:
            raise RuntimeError("Wildcard '*' is forbidden in CORS_ALLOWED_ORIGINS in production.")
        if cfg.safety_mode == "manual_review" and not cfg.invite_only:
            logger.warning(
                "SECURITY/OPS WARNING: APP_ENV=production is running with SAFETY_MODE=manual_review "
                "and INVITE_ONLY=false (open registration with 100%% manual review). "
                "Consider setting INVITE_ONLY=true during closed beta."
            )

    db = Database(cfg.database_url)
    policy = PolicyService()
    rate_limiter = RateLimiter(db, enabled=cfg.rate_limit_enabled)
    mailer = email_sender if email_sender is not None else build_email_sender(cfg)
    mfa_key = resolve_mfa_key(cfg.mfa_encryption_key, app_env=cfg.app_env)
    app_clock = clock or SystemClock()

    if llm_client is not None:
        resolved_client = llm_client
        resolved_model = safety_model_name or cfg.safety_model or "injected-llm"
    else:
        resolved_client, resolved_model = build_default_llm_client(
            cfg.safety_model,
            safety_dev_stub=cfg.safety_dev_stub,
            app_env=cfg.app_env,
        )
    safety_service = SafetyService(
        llm_client=resolved_client,
        model_name=resolved_model,
        safety_mode=cfg.safety_mode,
    )

    resolved_emb_provider = embedding_provider or build_embedding_provider(
        cfg.embedding_provider,
        dim=cfg.embedding_dim,
    )
    embedding_service = EmbeddingService(
        provider=resolved_emb_provider,
        dim=cfg.embedding_dim,
        similar_max=cfg.similar_max,
        similar_threshold=cfg.similar_threshold,
    )
    worker = JobWorker(
        db,
        safety_service,
        embedding_service=embedding_service,
        clock=app_clock,
        pending_ttl_days=cfg.thread_pending_ttl_days,
        idle_ttl_days=cfg.thread_idle_ttl_days,
    )

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        db.open()
        try:
            yield
        finally:
            db.close()

    app = FastAPI(
        title="AFTERHOURS API",
        version="1.0.0",
        description=(
            "AFTERHOURS MVP Backend API (18+ anonymous stories & delayed letters). "
            "Authentication uses the HttpOnly `ah_session` cookie; all authenticated "
            "write requests require the `X-CSRF-Token` header."
        ),
        lifespan=lifespan,
    )

    app.state.settings = cfg
    app.state.db = db
    app.state.policy = policy
    app.state.rate_limiter = rate_limiter
    app.state.email_sender = mailer
    app.state.safety_service = safety_service
    app.state.embedding_service = embedding_service
    app.state.worker = worker
    app.state.mfa_key = mfa_key
    app.state.clock = app_clock

    # CORS configured strictly from env var (default: localhost only).
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_allowed_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "X-CSRF-Token", "Idempotency-Key"],
        expose_headers=["X-CSRF-Token", "X-Request-Id", "Retry-After"],
    )

    @app.middleware("http")
    async def attach_request_id_and_security_guards(request: Request, call_next):
        request_id = str(uuid4())
        request.state.request_id = request_id

        # Enforce maximum request body size to mitigate large-payload DoS.
        max_bytes = cfg.max_request_body_bytes
        content_length = request.headers.get("content-length")
        too_large = False
        if content_length is not None:
            try:
                if int(content_length) > max_bytes:
                    too_large = True
            except ValueError:
                pass
        if not too_large and request.method in ("POST", "PATCH", "PUT"):
            body_bytes = await request.body()
            if len(body_bytes) > max_bytes:
                too_large = True

        if too_large:
            payload = ErrorResponse(
                error=ErrorDetail(
                    code=ErrorCode.VALIDATION_ERROR,
                    message="Request body exceeds maximum allowed size.",
                    request_id=request_id,
                )
            ).model_dump(mode="json", exclude_none=True)
            response = JSONResponse(status_code=413, content=payload)
        else:
            response = await call_next(request)

        response.headers.setdefault("X-Request-Id", request_id)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("Permissions-Policy", "geolocation=(), microphone=(), camera=()")
        if cfg.cookie_secure or cfg.app_env == "production":
            response.headers.setdefault(
                "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
            )
        return response

    register_exception_handlers(app)

    api_v1 = APIRouter(prefix="/api/v1")
    api_v1.include_router(auth.router)
    api_v1.include_router(mfa.router)
    api_v1.include_router(profiles.router)
    api_v1.include_router(rituals.router)
    api_v1.include_router(flagship.router)
    api_v1.include_router(posts.router)
    api_v1.include_router(similarity.router)
    api_v1.include_router(threads.router)
    api_v1.include_router(reports.router)
    api_v1.include_router(moderation.router)
    api_v1.include_router(admin.router)
    app.include_router(api_v1)

    @app.get("/health", tags=["system"], summary="Liveness probe")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get(
        "/ready",
        tags=["system"],
        summary="Readiness probe verifying live PostgreSQL connectivity",
    )
    def readiness():
        try:
            with db.connection(timeout=2.0) as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT 1")
                    cur.fetchone()
        except Exception:  # noqa: BLE001
            return JSONResponse(
                status_code=503,
                content={"status": "degraded", "database": "unreachable"},
            )
        return {"status": "ready", "database": "ok"}

    # Enrich OpenAPI schema with session cookie & CSRF security definitions for frontend codegen.
    def custom_openapi():
        if app.openapi_schema:
            return app.openapi_schema
        schema = get_openapi(
            title=app.title,
            version=app.version,
            description=app.description,
            routes=app.routes,
        )
        components = schema.setdefault("components", {})
        security_schemes = components.setdefault("securitySchemes", {})
        security_schemes["SessionCookie"] = {
            "type": "apiKey",
            "in": "cookie",
            "name": cfg.session_cookie_name,
            "description": "HttpOnly session cookie set on /api/v1/auth/register and /api/v1/auth/login.",
        }
        security_schemes["CsrfToken"] = {
            "type": "apiKey",
            "in": "header",
            "name": "X-CSRF-Token",
            "description": "Session-bound CSRF token required on all authenticated POST/PATCH/DELETE requests.",
        }
        app.openapi_schema = schema
        return app.openapi_schema

    app.openapi = custom_openapi  # type: ignore[method-assign]
    return app


app = create_app()
