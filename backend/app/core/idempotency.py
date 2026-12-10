"""PostgreSQL-backed 24-hour idempotency using the `idempotency_keys` table."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import UUID

from psycopg.types.json import Jsonb

from app.core.errors import AppError
from app.schemas.common import ErrorCode

MAX_IDEMPOTENCY_KEY_LEN = 128

_SENSITIVE_ENDPOINT_SUBSTRINGS = ("/auth/mfa/setup", "/auth/mfa/confirm", "/auth/mfa/verify", "/auth/mfa/disable")
_SENSITIVE_BODY_KEYS = frozenset(
    {
        "secret",
        "otpauth_uri",
        "password",
        "new_password",
        "code",
        "invite_code",
        "token",
        "raw_token",
        "reset_token",
    }
)


def _contains_sensitive_key(obj: Any) -> bool:
    if isinstance(obj, dict):
        for k, v in obj.items():
            if str(k).lower() in _SENSITIVE_BODY_KEYS or _contains_sensitive_key(v):
                return True
    elif isinstance(obj, list):
        return any(_contains_sensitive_key(item) for item in obj)
    return False


@dataclass(frozen=True)
class StoredIdempotentResponse:
    status_code: int
    body: dict[str, Any]


def normalize_idempotency_key(raw_key: str | None) -> str | None:
    if raw_key is None:
        return None
    key = raw_key.strip()
    if not key:
        return None
    if len(key) > MAX_IDEMPOTENCY_KEY_LEN:
        raise AppError(
            400,
            ErrorCode.VALIDATION_ERROR,
            f"Idempotency-Key must be at most {MAX_IDEMPOTENCY_KEY_LEN} characters.",
        )
    return key


def lookup_idempotency(
    cur,
    *,
    user_id: UUID,
    endpoint: str,
    key: str,
    ttl_hours: int = 24,
) -> StoredIdempotentResponse | None:
    """Return a valid cached response within ttl_hours, purging expired entries."""
    cur.execute(
        """
        SELECT status_code,
               response_json,
               (created_at > now() - make_interval(hours => %(ttl_hours)s)) AS is_fresh
        FROM idempotency_keys
        WHERE user_id = %(user_id)s AND endpoint = %(endpoint)s AND key = %(key)s
        """,
        {
            "user_id": user_id,
            "endpoint": endpoint,
            "key": key,
            "ttl_hours": ttl_hours,
        },
    )
    row = cur.fetchone()
    if row is None:
        return None
    if not row["is_fresh"]:
        cur.execute(
            """
            DELETE FROM idempotency_keys
            WHERE user_id = %(user_id)s AND endpoint = %(endpoint)s AND key = %(key)s
            """,
            {"user_id": user_id, "endpoint": endpoint, "key": key},
        )
        return None

    return StoredIdempotentResponse(
        status_code=int(row["status_code"]),
        body=row["response_json"],
    )


def save_idempotency(
    cur,
    *,
    user_id: UUID,
    endpoint: str,
    key: str,
    status_code: int,
    body: dict[str, Any],
) -> None:
    # Security guard (Decision 7e): NEVER persist MFA setup responses or bodies containing password/code/secret.
    if any(s in endpoint for s in _SENSITIVE_ENDPOINT_SUBSTRINGS) or _contains_sensitive_key(body):
        return

    cur.execute(
        """
        INSERT INTO idempotency_keys (user_id, endpoint, key, status_code, response_json)
        VALUES (%(user_id)s, %(endpoint)s, %(key)s, %(status_code)s, %(response_json)s)
        ON CONFLICT (user_id, endpoint, key) DO NOTHING
        """,
        {
            "user_id": user_id,
            "endpoint": endpoint,
            "key": key,
            "status_code": status_code,
            "response_json": Jsonb(body),
        },
    )
