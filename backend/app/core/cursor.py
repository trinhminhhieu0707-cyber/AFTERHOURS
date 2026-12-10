"""Opaque keyset pagination cursors."""
from __future__ import annotations

import base64
import json
from datetime import datetime
from uuid import UUID

from app.core.errors import AppError
from app.schemas.common import ErrorCode


def encode_cursor(created_at: datetime, row_id: UUID) -> str:
    raw = json.dumps(
        {"t": created_at.isoformat(), "i": str(row_id)},
        separators=(",", ":"),
    ).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode_cursor(cursor: str) -> tuple[datetime, UUID]:
    try:
        padding = "=" * (-len(cursor) % 4)
        decoded = base64.urlsafe_b64decode(cursor + padding).decode("utf-8")
        data = json.loads(decoded)
        if not isinstance(data, dict) or set(data) != {"t", "i"}:
            raise ValueError("Invalid cursor structure")
        return datetime.fromisoformat(data["t"]), UUID(data["i"])
    except Exception as exc:
        raise AppError(400, ErrorCode.VALIDATION_ERROR, "Invalid pagination cursor.") from exc

