"""Injectable UTC clock abstraction for deterministic time-based tests (no sleep)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Protocol


class Clock(Protocol):
    def now(self) -> datetime: ...


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(timezone.utc)


class ManualClock:
    """Mutable UTC clock used in tests to simulate delivery delays and thread expiry."""

    def __init__(self, initial: datetime | None = None) -> None:
        self._now = initial or datetime.now(timezone.utc)

    def now(self) -> datetime:
        return self._now

    def set(self, dt: datetime) -> None:
        self._now = dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)

    def advance(self, delta: timedelta) -> datetime:
        self._now = self._now + delta
        return self._now

