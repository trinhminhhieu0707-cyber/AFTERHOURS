"""CLI statistics report for the moderation queue.

Usage:
    PYTHONPATH=backend python -m app.scripts.queue_stats

Prints:
- Number of currently open moderation cases grouped by priority (3, 2, 1, 0).
- Age of the oldest open case.
- Counts of `in_progress` and `escalated` cases for operational visibility.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
from typing import Any

from app.config import get_settings
from app.db.pool import Database


def _format_age(seconds: float | None) -> str:
    if seconds is None:
        return "n/a"
    total = max(0, int(seconds))
    days, rem = divmod(total, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, secs = divmod(rem, 60)
    parts: list[str] = []
    if days:
        parts.append(f"{days}d")
    if hours or days:
        parts.append(f"{hours}h")
    if minutes or hours or days:
        parts.append(f"{minutes}m")
    parts.append(f"{secs}s")
    return " ".join(parts)


def get_queue_stats(db: Database, *, now: datetime | None = None) -> dict[str, Any]:
    """Collect open moderation queue counts by priority and oldest open case age."""
    current = now or datetime.now(timezone.utc)
    by_priority = {3: 0, 2: 0, 1: 0, 0: 0}

    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT priority, count(*) AS cnt
                FROM moderation_cases
                WHERE status = 'open'
                GROUP BY priority
                """
            )
            for row in cur.fetchall():
                by_priority[int(row["priority"])] = int(row["cnt"])

            cur.execute(
                """
                SELECT min(created_at) AS oldest_created_at
                FROM moderation_cases
                WHERE status = 'open'
                """
            )
            oldest_row = cur.fetchone()
            oldest_created_at = oldest_row["oldest_created_at"] if oldest_row else None

            cur.execute(
                """
                SELECT status::text AS status, count(*) AS cnt
                FROM moderation_cases
                WHERE status IN ('in_progress', 'escalated')
                GROUP BY status
                """
            )
            extra = {row["status"]: int(row["cnt"]) for row in cur.fetchall()}

    oldest_age_seconds: float | None = None
    if oldest_created_at is not None:
        oldest_age_seconds = max(0.0, (current - oldest_created_at).total_seconds())

    return {
        "open_total": sum(by_priority.values()),
        "open_by_priority": by_priority,
        "oldest_open_created_at": oldest_created_at,
        "oldest_open_age_seconds": oldest_age_seconds,
        "in_progress": extra.get("in_progress", 0),
        "escalated": extra.get("escalated", 0),
    }


def format_queue_stats(stats: dict[str, Any]) -> str:
    p = stats["open_by_priority"]
    oldest_iso = (
        stats["oldest_open_created_at"].isoformat()
        if stats["oldest_open_created_at"] is not None
        else "n/a"
    )
    age_str = _format_age(stats["oldest_open_age_seconds"])
    lines = [
        "AFTERHOURS Moderation Queue Stats",
        f"  Open total     : {stats['open_total']}",
        f"    Priority 3   : {p[3]} (khẩn / tự hại)",
        f"    Priority 2   : {p[2]} (personal_info / spam)",
        f"    Priority 1   : {p[1]} (thường)",
        f"    Priority 0   : {p[0]}",
        f"  Oldest open    : {age_str} ({oldest_iso})",
        f"  In progress    : {stats['in_progress']}",
        f"  Escalated      : {stats['escalated']}",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Show open moderation queue statistics by priority and oldest case age.",
    )
    parser.add_argument("--database-url", default=None, help="Override DATABASE_URL.")
    args = parser.parse_args(argv)

    settings = get_settings()
    db = Database(args.database_url or settings.database_url)
    db.open()
    try:
        stats = get_queue_stats(db)
        print(format_queue_stats(stats))
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

