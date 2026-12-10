"""TOTP MFA endpoints (/api/v1/auth/mfa/*)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response

from app.config import Settings
from app.core.audit import write_audit_log
from app.core.dependencies import (
    get_app_settings,
    get_client_ip,
    get_db,
    get_policy,
    get_rate_limiter,
    require_active_member_write,
)
from app.core.errors import AppError, error_responses
from app.core.mfa import (
    CURRENT_KEY_VERSION,
    build_provisioning_uri,
    decrypt_totp_secret,
    encrypt_totp_secret,
    generate_totp_secret,
    verify_totp_code,
)
from app.core.policy import Actor, PolicyService
from app.core.rate_limit import RATE_LIMIT_MFA_OTP, RATE_LIMIT_MFA_SETUP, RateLimiter
from app.core.security import hash_ip, verify_password
from app.db.pool import Database
from app.schemas.auth import (
    MfaConfirmRequest,
    MfaDisableRequest,
    MfaSetupRequest,
    MfaSetupResponse,
    MfaVerifyRequest,
    MfaVerifyResponse,
)
from app.schemas.common import ErrorCode

router = APIRouter(prefix="/auth/mfa", tags=["auth"])


def _get_mfa_key(request: Request) -> bytes:
    return request.app.state.mfa_key


@router.post(
    "/setup",
    status_code=200,
    response_model=MfaSetupResponse,
    summary="Initialize TOTP MFA secret (returns secret once; 409 if already confirmed)",
    responses=error_responses(
        400,
        401,
        403,
        409,
        429,
        descriptions={
            401: "INVALID_CREDENTIALS",
            409: "ACTION_NOT_ALLOWED (MFA already confirmed)",
        },
    ),
)
def mfa_setup(
    body: MfaSetupRequest,
    request: Request,
    response: Response,
    actor: Annotated[Actor, Depends(require_active_member_write)],
    db: Annotated[Database, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    rate_limiter: Annotated[RateLimiter, Depends(get_rate_limiter)],
) -> MfaSetupResponse:
    rate_limiter.check(f"mfa_setup:{actor.user_id}", *RATE_LIMIT_MFA_SETUP)
    mfa_key = _get_mfa_key(request)
    ip_digest = hash_ip(get_client_ip(request), settings.secret_key)

    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT password_hash, mfa_enabled FROM users WHERE id = %(uid)s FOR UPDATE",
                {"uid": actor.user_id},
            )
            u_row = cur.fetchone()
            if u_row is None or not verify_password(u_row["password_hash"], body.password):
                raise AppError(401, ErrorCode.INVALID_CREDENTIALS, "Invalid password.")

            cur.execute(
                "SELECT confirmed_at FROM user_mfa WHERE user_id = %(uid)s FOR UPDATE",
                {"uid": actor.user_id},
            )
            existing = cur.fetchone()
            if u_row["mfa_enabled"] or (existing is not None and existing["confirmed_at"] is not None):
                raise AppError(409, ErrorCode.ACTION_NOT_ALLOWED, "MFA is already enabled for this account.")

            secret = generate_totp_secret()
            enc = encrypt_totp_secret(
                secret,
                user_id=actor.user_id,
                key=mfa_key,
                key_version=CURRENT_KEY_VERSION,
            )
            cur.execute(
                """
                INSERT INTO user_mfa (user_id, secret_ciphertext, secret_nonce, key_version, confirmed_at, last_used_step)
                VALUES (%(uid)s, %(ct)s, %(nonce)s, %(kv)s, NULL, NULL)
                ON CONFLICT (user_id) DO UPDATE
                SET secret_ciphertext = EXCLUDED.secret_ciphertext,
                    secret_nonce = EXCLUDED.secret_nonce,
                    key_version = EXCLUDED.key_version,
                    confirmed_at = NULL,
                    last_used_step = NULL
                """,
                {
                    "uid": actor.user_id,
                    "ct": enc.ciphertext,
                    "nonce": enc.nonce,
                    "kv": enc.key_version,
                },
            )
            write_audit_log(
                cur,
                actor_id=actor.user_id,
                action="auth.mfa_setup",
                resource_type="user",
                resource_id=actor.user_id,
                metadata={"replaced_pending": existing is not None},
                ip_hash=ip_digest,
            )
        conn.commit()

    response.headers["Cache-Control"] = "no-store"
    uri = build_provisioning_uri(secret, email=actor.email, issuer=settings.mfa_issuer)
    return MfaSetupResponse(secret=secret, otpauth_uri=uri)


@router.post(
    "/confirm",
    status_code=204,
    summary="Confirm pending TOTP MFA setup with a 6-digit code",
    responses=error_responses(
        400,
        401,
        403,
        409,
        429,
        descriptions={
            401: "INVALID_CREDENTIALS (wrong OTP code)",
            409: "ACTION_NOT_ALLOWED (MFA already confirmed)",
            429: "RATE_LIMITED",
        },
    ),
)
def mfa_confirm(
    body: MfaConfirmRequest,
    request: Request,
    actor: Annotated[Actor, Depends(require_active_member_write)],
    db: Annotated[Database, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    rate_limiter: Annotated[RateLimiter, Depends(get_rate_limiter)],
) -> Response:
    rate_limiter.check(f"mfa_otp:{actor.user_id}", *RATE_LIMIT_MFA_OTP)
    mfa_key = _get_mfa_key(request)
    ip_digest = hash_ip(get_client_ip(request), settings.secret_key)

    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT secret_ciphertext, secret_nonce, key_version, confirmed_at, last_used_step
                FROM user_mfa
                WHERE user_id = %(uid)s
                FOR UPDATE
                """,
                {"uid": actor.user_id},
            )
            row = cur.fetchone()
            if row is None:
                raise AppError(400, ErrorCode.VALIDATION_ERROR, "MFA setup has not been initiated.")
            if row["confirmed_at"] is not None:
                raise AppError(409, ErrorCode.ACTION_NOT_ALLOWED, "MFA is already confirmed.")

            secret = decrypt_totp_secret(
                bytes(row["secret_ciphertext"]),
                bytes(row["secret_nonce"]),
                user_id=actor.user_id,
                key=mfa_key,
                key_version=int(row["key_version"]),
            )
            matched_step = verify_totp_code(secret, body.code, last_used_step=row["last_used_step"])
            if matched_step is None:
                write_audit_log(
                    cur,
                    actor_id=actor.user_id,
                    action="auth.mfa_confirm_failed",
                    resource_type="user",
                    resource_id=actor.user_id,
                    ip_hash=ip_digest,
                )
                conn.commit()
                raise AppError(401, ErrorCode.INVALID_CREDENTIALS, "Invalid MFA code.")

            cur.execute(
                """
                UPDATE user_mfa
                SET confirmed_at = now(), last_used_step = %(step)s
                WHERE user_id = %(uid)s
                """,
                {"uid": actor.user_id, "step": matched_step},
            )
            cur.execute(
                "UPDATE users SET mfa_enabled = true WHERE id = %(uid)s",
                {"uid": actor.user_id},
            )
            cur.execute(
                "UPDATE sessions SET mfa_verified_at = now() WHERE id = %(sid)s",
                {"sid": actor.session_id},
            )
            write_audit_log(
                cur,
                actor_id=actor.user_id,
                action="auth.mfa_confirm",
                resource_type="user",
                resource_id=actor.user_id,
                ip_hash=ip_digest,
            )
        conn.commit()

    return Response(status_code=204)


@router.post(
    "/verify",
    status_code=200,
    response_model=MfaVerifyResponse,
    summary="Verify TOTP code to step up the current session (8h for mod, 15m for admin)",
    responses=error_responses(
        400,
        401,
        403,
        429,
        descriptions={
            401: "INVALID_CREDENTIALS (wrong or replayed OTP code)",
            403: "MFA_REQUIRED (MFA not enabled) or FORBIDDEN (CSRF)",
            429: "RATE_LIMITED",
        },
    ),
)
def mfa_verify(
    body: MfaVerifyRequest,
    request: Request,
    actor: Annotated[Actor, Depends(require_active_member_write)],
    db: Annotated[Database, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    rate_limiter: Annotated[RateLimiter, Depends(get_rate_limiter)],
) -> MfaVerifyResponse:
    rate_limiter.check(f"mfa_otp:{actor.user_id}", *RATE_LIMIT_MFA_OTP)
    mfa_key = _get_mfa_key(request)
    ip_digest = hash_ip(get_client_ip(request), settings.secret_key)

    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT secret_ciphertext, secret_nonce, key_version, confirmed_at, last_used_step
                FROM user_mfa
                WHERE user_id = %(uid)s
                FOR UPDATE
                """,
                {"uid": actor.user_id},
            )
            row = cur.fetchone()
            if not actor.mfa_enabled or row is None or row["confirmed_at"] is None:
                raise AppError(403, ErrorCode.MFA_REQUIRED, "MFA is not enabled on this account.")

            secret = decrypt_totp_secret(
                bytes(row["secret_ciphertext"]),
                bytes(row["secret_nonce"]),
                user_id=actor.user_id,
                key=mfa_key,
                key_version=int(row["key_version"]),
            )
            matched_step = verify_totp_code(secret, body.code, last_used_step=row["last_used_step"])
            if matched_step is None:
                write_audit_log(
                    cur,
                    actor_id=actor.user_id,
                    action="auth.mfa_verify_failed",
                    resource_type="user",
                    resource_id=actor.user_id,
                    ip_hash=ip_digest,
                )
                conn.commit()
                raise AppError(401, ErrorCode.INVALID_CREDENTIALS, "Invalid or replayed MFA code.")

            cur.execute(
                "UPDATE user_mfa SET last_used_step = %(step)s WHERE user_id = %(uid)s",
                {"uid": actor.user_id, "step": matched_step},
            )
            cur.execute(
                """
                UPDATE sessions
                SET mfa_verified_at = now()
                WHERE id = %(sid)s
                RETURNING mfa_verified_at
                """,
                {"sid": actor.session_id},
            )
            verified_at: datetime = cur.fetchone()["mfa_verified_at"]
            write_audit_log(
                cur,
                actor_id=actor.user_id,
                action="auth.mfa_verify",
                resource_type="user",
                resource_id=actor.user_id,
                ip_hash=ip_digest,
            )
        conn.commit()

    ttl = (
        timedelta(minutes=settings.mfa_admin_ttl_minutes)
        if actor.role == "admin"
        else timedelta(hours=settings.mfa_mod_ttl_hours)
    )
    return MfaVerifyResponse(mfa_verified_at=verified_at, expires_at=verified_at + ttl)


@router.post(
    "/disable",
    status_code=204,
    summary="Disable MFA (member accounts only; staff cannot self-disable)",
    responses=error_responses(
        400,
        401,
        403,
        429,
        descriptions={
            401: "INVALID_CREDENTIALS",
            403: "FORBIDDEN (moderators/admins cannot self-disable MFA)",
            429: "RATE_LIMITED",
        },
    ),
)
def mfa_disable(
    body: MfaDisableRequest,
    request: Request,
    actor: Annotated[Actor, Depends(require_active_member_write)],
    policy: Annotated[PolicyService, Depends(get_policy)],
    db: Annotated[Database, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    rate_limiter: Annotated[RateLimiter, Depends(get_rate_limiter)],
) -> Response:
    policy.authorize_mfa_disable(actor)

    rate_limiter.check(f"mfa_otp:{actor.user_id}", *RATE_LIMIT_MFA_OTP)
    mfa_key = _get_mfa_key(request)
    ip_digest = hash_ip(get_client_ip(request), settings.secret_key)

    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT password_hash, mfa_enabled FROM users WHERE id = %(uid)s FOR UPDATE",
                {"uid": actor.user_id},
            )
            u_row = cur.fetchone()
            if u_row is None or not verify_password(u_row["password_hash"], body.password):
                raise AppError(401, ErrorCode.INVALID_CREDENTIALS, "Invalid password.")

            cur.execute(
                """
                SELECT secret_ciphertext, secret_nonce, key_version, confirmed_at, last_used_step
                FROM user_mfa
                WHERE user_id = %(uid)s
                FOR UPDATE
                """,
                {"uid": actor.user_id},
            )
            row = cur.fetchone()
            if not u_row["mfa_enabled"] or row is None or row["confirmed_at"] is None:
                raise AppError(400, ErrorCode.VALIDATION_ERROR, "MFA is not enabled on this account.")

            secret = decrypt_totp_secret(
                bytes(row["secret_ciphertext"]),
                bytes(row["secret_nonce"]),
                user_id=actor.user_id,
                key=mfa_key,
                key_version=int(row["key_version"]),
            )
            matched_step = verify_totp_code(secret, body.code, last_used_step=row["last_used_step"])
            if matched_step is None:
                raise AppError(401, ErrorCode.INVALID_CREDENTIALS, "Invalid MFA code.")

            cur.execute("DELETE FROM user_mfa WHERE user_id = %(uid)s", {"uid": actor.user_id})
            cur.execute("UPDATE users SET mfa_enabled = false WHERE id = %(uid)s", {"uid": actor.user_id})
            cur.execute(
                "UPDATE sessions SET mfa_verified_at = NULL WHERE user_id = %(uid)s",
                {"uid": actor.user_id},
            )
            write_audit_log(
                cur,
                actor_id=actor.user_id,
                action="auth.mfa_disable",
                resource_type="user",
                resource_id=actor.user_id,
                ip_hash=ip_digest,
            )
        conn.commit()

    return Response(status_code=204)
