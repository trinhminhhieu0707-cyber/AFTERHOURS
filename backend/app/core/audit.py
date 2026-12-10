"""Append-only audit logging helper (`audit_logs` table, always in caller's transaction)."""
from __future__ import annotations

from typing import Any
from uuid import UUID

from psycopg.types.json import Jsonb

_FORBIDDEN_METADATA_KEYS = frozenset(
    {
        "password",
        "new_password",
        "code",
        "invite_code",
        "token",
        "raw_token",
        "reset_token",
        "secret",
        "otpauth_uri",
        "content",
    }
)


def _sanitize_value(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _sanitize_value(v) for k, v in value.items() if str(k).lower() not in _FORBIDDEN_METADATA_KEYS}
    if isinstance(value, list):
        return [_sanitize_value(item) for item in value]
    return value


def _sanitize_metadata(metadata: dict[str, Any] | None) -> dict[str, Any]:
    if not metadata:
        return {}
    return _sanitize_value(metadata)


def write_audit_log(
    cur,
    *,
    actor_id: UUID | None,
    action: str,
    resource_type: str,
    resource_id: UUID | None = None,
    metadata: dict[str, Any] | None = None,
    ip_hash: str | None = None,
) -> None:
    """Insert an immutable audit_logs row in the current DB transaction."""
    cur.execute(
        """
        INSERT INTO audit_logs (actor_id, action, resource_type, resource_id, metadata, ip_hash)
        VALUES (%(actor_id)s, %(action)s, %(resource_type)s, %(resource_id)s, %(metadata)s, %(ip_hash)s)
        """,
        {
            "actor_id": actor_id,
            "action": action,
            "resource_type": resource_type,
            "resource_id": resource_id,
            "metadata": Jsonb(_sanitize_metadata(metadata)),
            "ip_hash": ip_hash,
        },
    )

