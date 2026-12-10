"""Product event tracking (`events` table) — strictly excludes user content and PII."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from psycopg.types.json import Jsonb

EVENT_STORY_CREATED = "story_created"
EVENT_SIMILAR_SHOWN = "similar_shown"
EVENT_RESONANCE_CLICKED = "resonance_clicked"
EVENT_LETTER_SENT = "letter_sent"
EVENT_THREAD_CONTINUED = "thread_continued"
EVENT_D7_RETURN = "d7_return"

_FORBIDDEN_PAYLOAD_KEYS = frozenset(
    {
        "content",
        "text",
        "body",
        "excerpt",
        "password",
        "new_password",
        "secret",
        "code",
        "invite_code",
        "token",
        "raw_token",
        "reset_token",
        "email",
        "nickname",
    }
)


def _sanitize_value(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _sanitize_value(v) for k, v in value.items() if str(k).lower() not in _FORBIDDEN_PAYLOAD_KEYS}
    if isinstance(value, list):
        return [_sanitize_value(item) for item in value]
    return value


def _sanitize_event_payload(payload: dict[str, Any] | None) -> dict[str, Any]:
    if not payload:
        return {}
    return _sanitize_value(payload)


def record_event(
    cur,
    *,
    user_id: UUID | None,
    event_type: str,
    payload: dict[str, Any] | None = None,
    created_at: datetime | None = None,
) -> None:
    ts = created_at or datetime.now(timezone.utc)
    cur.execute(
        """
        INSERT INTO events (user_id, event_type, payload, created_at)
        VALUES (%(uid)s, %(etype)s, %(payload)s, %(ts)s)
        """,
        {
            "uid": user_id,
            "etype": event_type,
            "payload": Jsonb(_sanitize_event_payload(payload)),
            "ts": ts,
        },
    )


def maybe_record_d7_return(cur, *, user_id: UUID, now: datetime) -> bool:
    """Idempotently record `d7_return` once a user returns >= 7 days after signup."""
    cutoff = now - timedelta(days=7)
    cur.execute(
        """
        SELECT created_at
        FROM users
        WHERE id = %(uid)s
          AND status = 'active'
          AND created_at <= %(cutoff)s
          AND NOT EXISTS (
              SELECT 1 FROM events e
              WHERE e.user_id = %(uid)s AND e.event_type = %(etype)s
          )
        """,
        {"uid": user_id, "cutoff": cutoff, "etype": EVENT_D7_RETURN},
    )
    row = cur.fetchone()
    if row is None:
        return False
    days_since = max(7, int((now - row["created_at"]).total_seconds() // 86400))
    record_event(
        cur,
        user_id=user_id,
        event_type=EVENT_D7_RETURN,
        payload={"days_since_signup": days_since},
        created_at=now,
    )
    return True

