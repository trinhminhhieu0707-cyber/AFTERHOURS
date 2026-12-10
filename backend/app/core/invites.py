"""Closed-beta invite code generation, hashing, validation, and management.

Security guarantees:
- Codes have format `AH-XXXX-XXXX` using an unambiguous alphabet (excludes 0, O, 1, I, L)
  generated with `secrets.choice`.
- Database stores ONLY SHA-256 hashes (`invite_codes.code_hash`); plaintext codes are
  returned once at creation time and NEVER logged or saved in `audit_logs`.
- Validation uses `SELECT ... FOR UPDATE` inside the registration transaction so
  concurrent registrations cannot exceed `max_uses`.
- All invalid/missing/expired/exhausted/revoked failures return the exact same generic
  error message and `details={"field": "invite_code"}` (no oracle distinguishing reasons).
"""
from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from app.core.audit import write_audit_log
from app.core.errors import AppError
from app.core.security import hash_token
from app.db.pool import Database
from app.schemas.common import ErrorCode

# Unambiguous uppercase alphanumeric alphabet (excludes 0, O, 1, I, L).
INVITE_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
INVITE_INVALID_MESSAGE = "Invalid or unavailable invite code."


def generate_invite_code() -> str:
    """Generate a cryptographically random invite code in format `AH-XXXX-XXXX`."""
    part1 = "".join(secrets.choice(INVITE_ALPHABET) for _ in range(4))
    part2 = "".join(secrets.choice(INVITE_ALPHABET) for _ in range(4))
    return f"AH-{part1}-{part2}"


def normalize_invite_code(raw: str) -> str:
    return raw.strip().upper()


def hash_invite_code(raw: str) -> str:
    return hash_token(normalize_invite_code(raw))


def invalid_invite_error() -> AppError:
    """Single uniform error for missing, invalid, expired, exhausted, or revoked invite codes."""
    return AppError(
        400,
        ErrorCode.VALIDATION_ERROR,
        INVITE_INVALID_MESSAGE,
        details={"field": "invite_code"},
    )


def consume_invite_code_in_tx(
    cur,
    *,
    raw_code: str | None,
    now: datetime,
) -> UUID | None:
    """Lock and atomically consume one use of an invite code inside the caller's transaction.

    Returns the `invite_codes.id` if valid and consumed, or `None` for ANY failure
    (missing, unknown, revoked, expired, or exhausted).
    """
    if raw_code is None:
        return None
    cleaned = normalize_invite_code(raw_code)
    if not cleaned:
        return None

    code_hash = hash_token(cleaned)
    cur.execute(
        """
        SELECT id, max_uses, used_count, expires_at, revoked_at
        FROM invite_codes
        WHERE code_hash = %(code_hash)s
        FOR UPDATE
        """,
        {"code_hash": code_hash},
    )
    row = cur.fetchone()
    if row is None:
        return None
    if row["revoked_at"] is not None:
        return None
    if row["expires_at"] is not None and row["expires_at"] <= now:
        return None
    if int(row["used_count"]) >= int(row["max_uses"]):
        return None

    cur.execute(
        """
        UPDATE invite_codes
        SET used_count = used_count + 1
        WHERE id = %(id)s AND used_count < max_uses
        RETURNING id
        """,
        {"id": row["id"]},
    )
    updated = cur.fetchone()
    return updated["id"] if updated is not None else None


def create_invite_codes(
    db: Database,
    *,
    admin_id: UUID,
    count: int = 1,
    max_uses: int = 1,
    expires_days: int | None = None,
    label: str | None = None,
    now: datetime | None = None,
    via: str = "cli",
) -> list[dict[str, Any]]:
    """Create `count` invite codes and record audit logs (never storing plaintext codes)."""
    if count < 1 or count > 500:
        raise ValueError("count must be between 1 and 500")
    if max_uses < 1:
        raise ValueError("max_uses must be at least 1")
    if expires_days is not None and expires_days < 1:
        raise ValueError("expires_days must be at least 1")

    ts = now or datetime.now(timezone.utc)
    expires_at = ts + timedelta(days=expires_days) if expires_days is not None else None
    clean_label = label.strip() if label and label.strip() else None

    created: list[dict[str, Any]] = []
    with db.connection() as conn:
        with conn.cursor() as cur:
            for _ in range(count):
                raw_code = generate_invite_code()
                digest = hash_invite_code(raw_code)
                cur.execute(
                    """
                    INSERT INTO invite_codes (
                        code_hash, label, max_uses, used_count, expires_at, created_by, created_at
                    )
                    VALUES (
                        %(code_hash)s, %(label)s, %(max_uses)s, 0, %(expires_at)s, %(created_by)s, %(created_at)s
                    )
                    RETURNING id, created_at
                    """,
                    {
                        "code_hash": digest,
                        "label": clean_label,
                        "max_uses": max_uses,
                        "expires_at": expires_at,
                        "created_by": admin_id,
                        "created_at": ts,
                    },
                )
                row = cur.fetchone()
                invite_id = row["id"]
                write_audit_log(
                    cur,
                    actor_id=admin_id,
                    action="admin.create_invite",
                    resource_type="invite_code",
                    resource_id=invite_id,
                    metadata={
                        "max_uses": max_uses,
                        "expires_days": expires_days,
                        "label": clean_label,
                        "via": via,
                    },
                )
                created.append(
                    {
                        "id": invite_id,
                        "code": raw_code,
                        "label": clean_label,
                        "max_uses": max_uses,
                        "expires_at": expires_at,
                        "created_at": row["created_at"],
                    }
                )
        conn.commit()
    return created


def list_invite_codes(db: Database, *, now: datetime | None = None) -> list[dict[str, Any]]:
    ts = now or datetime.now(timezone.utc)
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, label, max_uses, used_count, expires_at, revoked_at, created_at
                FROM invite_codes
                ORDER BY created_at DESC, id ASC
                """
            )
            rows = cur.fetchall()

    items: list[dict[str, Any]] = []
    for r in rows:
        if r["revoked_at"] is not None:
            status = "revoked"
        elif r["expires_at"] is not None and r["expires_at"] <= ts:
            status = "expired"
        elif int(r["used_count"]) >= int(r["max_uses"]):
            status = "exhausted"
        else:
            status = "active"
        items.append(
            {
                "id": r["id"],
                "label": r["label"],
                "max_uses": int(r["max_uses"]),
                "used_count": int(r["used_count"]),
                "status": status,
                "expires_at": r["expires_at"],
                "revoked_at": r["revoked_at"],
                "created_at": r["created_at"],
            }
        )
    return items


def revoke_invite_code(
    db: Database,
    *,
    admin_id: UUID,
    invite_id: UUID,
    via: str = "cli",
) -> bool:
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE invite_codes
                SET revoked_at = COALESCE(revoked_at, now())
                WHERE id = %(id)s
                RETURNING id
                """,
                {"id": invite_id},
            )
            row = cur.fetchone()
            if row is None:
                return False
            write_audit_log(
                cur,
                actor_id=admin_id,
                action="admin.revoke_invite",
                resource_type="invite_code",
                resource_id=invite_id,
                metadata={"via": via},
            )
        conn.commit()
    return True

