"""PostgreSQL-backed fixed-window rate limiter using the `rate_limits` table."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.core.errors import AppError
from app.db.pool import Database
from app.schemas.common import ErrorCode

# Rate limits defined in docs/api_spec.md section 13: (max_requests, window_seconds)
RATE_LIMIT_LOGIN = (5, 15 * 60)
RATE_LIMIT_REGISTER = (5, 60 * 60)
RATE_LIMIT_FORGOT_PASSWORD = (3, 60 * 60)
RATE_LIMIT_RESEND_VERIFICATION = (3, 60 * 60)
RATE_LIMIT_POST_CREATE = (10, 24 * 60 * 60)
RATE_LIMIT_THREAD_CREATE = (5, 24 * 60 * 60)
RATE_LIMIT_MESSAGE_CREATE = (20, 24 * 60 * 60)
RATE_LIMIT_RESONANCE = (100, 24 * 60 * 60)
RATE_LIMIT_REPORT_CREATE = (20, 24 * 60 * 60)
RATE_LIMIT_SESSION_GENERAL = (120, 60)
RATE_LIMIT_MFA_OTP = (5, 15 * 60)
RATE_LIMIT_MFA_SETUP = (10, 60 * 60)
RATE_LIMIT_PUBLIC_TOKEN = (10, 15 * 60)
RATE_LIMIT_INVITE_FAIL = (5, 60 * 60)
RATE_LIMIT_CAPSULE_CREATE = (10, 24 * 60 * 60)
RATE_LIMIT_NIGHT_GLOW = (5, 24 * 60 * 60)
RATE_LIMIT_DOOR_ENTER = (6, 24 * 60 * 60)
RATE_LIMIT_DOOR_ANSWER = (30, 24 * 60 * 60)

_INCREMENT_RATE_LIMIT_SQL = """
INSERT INTO rate_limits (bucket, window_start, count)
VALUES (%(bucket)s, %(window_start)s, 1)
ON CONFLICT (bucket, window_start)
DO UPDATE SET count = rate_limits.count + 1
RETURNING count
"""


class RateLimiter:
    """Atomically tracks and enforces rate limits in PostgreSQL.

    Uses an independent short transaction so failed requests (e.g. wrong password
    on /auth/login) still count against the caller's quota.
    """

    def __init__(self, db: Database, *, enabled: bool = True) -> None:
        self._db = db
        self.enabled = enabled

    def _window_bounds(self, window_seconds: int) -> tuple[datetime, datetime, datetime]:
        now = datetime.now(timezone.utc)
        now_epoch = int(now.timestamp())
        window_start_epoch = (now_epoch // window_seconds) * window_seconds
        window_start = datetime.fromtimestamp(window_start_epoch, tz=timezone.utc)
        window_end = window_start + timedelta(seconds=window_seconds)
        return now, window_start, window_end

    def assert_not_exceeded(self, bucket: str, limit: int, window_seconds: int) -> None:
        """Raise 429 RATE_LIMITED if the bucket has already reached `limit` (without incrementing)."""
        if not self.enabled:
            return
        now, window_start, window_end = self._window_bounds(window_seconds)
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT count FROM rate_limits
                    WHERE bucket = %(bucket)s AND window_start = %(window_start)s
                    """,
                    {"bucket": bucket, "window_start": window_start},
                )
                row = cur.fetchone()
        count = int(row["count"]) if row is not None else 0
        if count >= limit:
            retry_after = max(1, int((window_end - now).total_seconds()))
            raise AppError(
                429,
                ErrorCode.RATE_LIMITED,
                "Rate limit exceeded. Please try again later.",
                headers={"Retry-After": str(retry_after)},
            )

    def record_hit(self, bucket: str, window_seconds: int) -> int:
        """Atomically increment a rate limit bucket in an independent short transaction."""
        if not self.enabled:
            return 0
        _now, window_start, _window_end = self._window_bounds(window_seconds)
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    _INCREMENT_RATE_LIMIT_SQL,
                    {"bucket": bucket, "window_start": window_start},
                )
                row = cur.fetchone()
            conn.commit()
        return int(row["count"])

    def check(self, bucket: str, limit: int, window_seconds: int) -> None:
        if not self.enabled:
            return

        now, window_start, window_end = self._window_bounds(window_seconds)
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    _INCREMENT_RATE_LIMIT_SQL,
                    {"bucket": bucket, "window_start": window_start},
                )
                row = cur.fetchone()
            conn.commit()

        count = int(row["count"])
        if count > limit:
            retry_after = max(1, int((window_end - now).total_seconds()))
            raise AppError(
                429,
                ErrorCode.RATE_LIMITED,
                "Rate limit exceeded. Please try again later.",
                headers={"Retry-After": str(retry_after)},
            )

