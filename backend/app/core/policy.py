"""Shared PolicyService: single source of truth for ALL authorization & access rules.

Per docs/api_spec.md section 3:
- No route may implement its own permission or ownership logic.
- Unauthorized resources belonging to other users return 404 NOT_FOUND (never 403).
- Blocked interactions return generic 403 ACTION_NOT_ALLOWED without disclosing why.
- Suspended/banned accounts receive 403 ACCOUNT_RESTRICTED except allowed auth/support routes.
- Content write operations require verified email (M✓ -> else 403 EMAIL_NOT_VERIFIED).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from uuid import UUID

from app.core.errors import AppError
from app.core.security import verify_csrf_token
from app.schemas.common import ErrorCode
from app.schemas.report import ReportTargetType


@dataclass(frozen=True)
class Actor:
    user_id: UUID
    email: str
    nickname: str
    role: str
    status: str
    email_verified: bool
    mfa_enabled: bool
    session_id: UUID
    session_token_hash: str
    mfa_verified_at: datetime | None = None


@dataclass(frozen=True)
class PostReadDecision:
    is_owner: bool


@dataclass(frozen=True)
class PostOwnerRecord:
    post_id: UUID
    status: str


@dataclass(frozen=True)
class ReportTargetResolution:
    target_post_id: UUID | None = None
    target_message_id: UUID | None = None
    target_user_id: UUID | None = None


_RULE_3_OTHER_POST_SQL = """
SELECT p.user_id AS author_id
FROM posts p
JOIN users u ON u.id = p.user_id
WHERE p.id = %(post_id)s
  AND p.status = 'published'
  AND p.user_id <> %(actor_id)s
  AND u.status = 'active'
  AND NOT EXISTS (
      SELECT 1 FROM blocked_pairs b
      WHERE b.user_a = %(actor_id)s AND b.user_b = p.user_id
  )
  AND (
      EXISTS (
          SELECT 1 FROM similar_impressions si
          WHERE si.user_id = %(actor_id)s AND si.recommended_post_id = p.id
      )
      OR EXISTS (
          SELECT 1 FROM letter_threads lt
          WHERE lt.post_id = p.id
            AND (lt.initiator_id = %(actor_id)s OR lt.author_id = %(actor_id)s)
      )
      OR EXISTS (
          SELECT 1 FROM daily_bottles db
          WHERE db.user_id = %(actor_id)s AND db.post_id = p.id
      )
      OR EXISTS (
          SELECT 1 FROM unsent_pickups up
          WHERE up.user_id = %(actor_id)s AND up.post_id = p.id
      )
  )
"""


class PolicyService:
    """Centralized authorization and visibility engine."""

    def require_authenticated(self, actor: Actor | None, *, allow_restricted: bool = False) -> Actor:
        if actor is None or actor.status == "deleted":
            raise AppError(401, ErrorCode.UNAUTHENTICATED, "Authentication required.")
        if not allow_restricted and actor.status in ("suspended", "banned"):
            raise AppError(403, ErrorCode.ACCOUNT_RESTRICTED, "Account is restricted.")
        return actor

    def require_email_verified(self, actor: Actor | None) -> Actor:
        active = self.require_authenticated(actor, allow_restricted=False)
        if not active.email_verified:
            raise AppError(403, ErrorCode.EMAIL_NOT_VERIFIED, "Email verification is required for this action.")
        return active

    def is_mfa_session_fresh(
        self,
        actor: Actor,
        *,
        mod_ttl_hours: int = 8,
        admin_ttl_minutes: int = 15,
        now: datetime | None = None,
    ) -> bool:
        if not actor.mfa_enabled or actor.mfa_verified_at is None:
            return False
        current = now or datetime.now(timezone.utc)
        ttl = timedelta(minutes=admin_ttl_minutes) if actor.role == "admin" else timedelta(hours=mod_ttl_hours)
        return (current - actor.mfa_verified_at) <= ttl

    def require_moderator(
        self,
        actor: Actor | None,
        *,
        mod_ttl_hours: int = 8,
        now: datetime | None = None,
    ) -> Actor:
        active = self.require_authenticated(actor, allow_restricted=False)
        if active.role not in ("moderator", "admin"):
            raise AppError(403, ErrorCode.FORBIDDEN, "Moderator permissions required.")
        current = now or datetime.now(timezone.utc)
        if (
            not active.mfa_enabled
            or active.mfa_verified_at is None
            or (current - active.mfa_verified_at) > timedelta(hours=mod_ttl_hours)
        ):
            raise AppError(403, ErrorCode.MFA_REQUIRED, "Multi-factor authentication is required.")
        return active

    def require_admin(
        self,
        actor: Actor | None,
        *,
        admin_ttl_minutes: int = 15,
        now: datetime | None = None,
    ) -> Actor:
        active = self.require_authenticated(actor, allow_restricted=False)
        if active.role != "admin":
            raise AppError(403, ErrorCode.FORBIDDEN, "Admin permissions required.")
        current = now or datetime.now(timezone.utc)
        if (
            not active.mfa_enabled
            or active.mfa_verified_at is None
            or (current - active.mfa_verified_at) > timedelta(minutes=admin_ttl_minutes)
        ):
            raise AppError(403, ErrorCode.MFA_REQUIRED, "Recent multi-factor authentication is required.")
        return active

    def authorize_case_resolution(
        self,
        actor: Actor,
        *,
        target_author_id: UUID | None,
        sanction_type: str | None = None,
        sanction_ends_at: datetime | None = None,
        now: datetime | None = None,
    ) -> None:
        """Enforce conflict-of-interest and moderator sanction bounds (max 7-day suspension, no ban)."""
        if target_author_id is not None and target_author_id == actor.user_id:
            raise AppError(
                403,
                ErrorCode.CONFLICT_OF_INTEREST,
                "Moderators cannot resolve cases involving their own content.",
            )
        if sanction_type is None:
            return
        current = now or datetime.now(timezone.utc)
        if sanction_type == "suspension":
            if sanction_ends_at is None or sanction_ends_at <= current:
                raise AppError(
                    400,
                    ErrorCode.VALIDATION_ERROR,
                    "Suspension requires an ends_at timestamp in the future.",
                )
            if actor.role == "moderator" and (sanction_ends_at - current) > timedelta(days=7):
                raise AppError(
                    403,
                    ErrorCode.FORBIDDEN,
                    "Moderators can only issue suspensions up to 7 days; escalate to admin for longer sanctions.",
                )
        elif sanction_type == "ban":
            if actor.role == "moderator":
                raise AppError(
                    403,
                    ErrorCode.FORBIDDEN,
                    "Moderators cannot ban accounts; escalate to admin.",
                )

    def authorize_admin_role_change(
        self,
        actor: Actor,
        *,
        target_user_id: UUID,
        current_role: str,
        new_role: str,
        active_admin_count: int,
    ) -> None:
        if current_role == "admin" and new_role != "admin" and active_admin_count <= 1:
            raise AppError(409, ErrorCode.LAST_ADMIN, "Cannot demote the last active admin.")
        if target_user_id == actor.user_id and new_role != current_role:
            raise AppError(403, ErrorCode.FORBIDDEN, "Admins cannot change their own role.")

    def authorize_mfa_disable(self, actor: Actor) -> None:
        if actor.role in ("moderator", "admin"):
            raise AppError(403, ErrorCode.FORBIDDEN, "Staff accounts cannot disable MFA directly.")

    # ------------------------------------------------------------------
    # Parallel Stories, Resonance, Feedback, Letter Threads
    # ------------------------------------------------------------------
    def authorize_post_similar(self, cur, actor: Actor | None, post_id: UUID) -> None:
        """GET /posts/{id}/similar: caller must own the source post and it must be published."""
        owned = self.authorize_post_owner(cur, actor, post_id)
        if owned.status != "published":
            raise AppError(409, ErrorCode.POST_NOT_PUBLISHED, "Post is not published.")

    def authorize_post_resonance_create(
        self,
        cur,
        actor: Actor | None,
        post_id: UUID,
        *,
        from_post_id: UUID | None = None,
    ) -> None:
        verified = self.require_email_verified(actor)
        cur.execute("SELECT user_id, status::text AS status FROM posts WHERE id = %(pid)s", {"pid": post_id})
        row = cur.fetchone()
        if row is None:
            raise AppError(404, ErrorCode.NOT_FOUND, "Resource not found.")
        if row["user_id"] == verified.user_id:
            raise AppError(403, ErrorCode.CANNOT_RESONATE_OWN_POST, "Cannot resonate with your own post.")

        author_id = self._find_rule3_other_post_author(cur, verified.user_id, post_id)
        if author_id is None:
            # If user had visibility (impression/thread) but is now blocked, return 403 ACTION_NOT_ALLOWED.
            if self._had_post_exposure(cur, verified.user_id, post_id) and self.is_blocked(cur, verified.user_id, row["user_id"]):
                raise AppError(403, ErrorCode.ACTION_NOT_ALLOWED, "This action is not allowed.")
            raise AppError(404, ErrorCode.NOT_FOUND, "Resource not found.")

        if from_post_id is not None:
            cur.execute(
                "SELECT 1 FROM posts WHERE id = %(fpid)s AND user_id = %(uid)s",
                {"fpid": from_post_id, "uid": verified.user_id},
            )
            if cur.fetchone() is None:
                raise AppError(404, ErrorCode.NOT_FOUND, "Resource not found.")

    def authorize_post_resonance_delete(self, cur, actor: Actor | None, post_id: UUID) -> None:
        verified = self.require_email_verified(actor)
        cur.execute(
            "SELECT 1 FROM resonances WHERE user_id = %(uid)s AND post_id = %(pid)s",
            {"uid": verified.user_id, "pid": post_id},
        )
        if cur.fetchone() is None:
            raise AppError(404, ErrorCode.NOT_FOUND, "Resource not found.")

    def authorize_impression_owner(self, cur, actor: Actor | None, impression_id: UUID) -> None:
        active = self.require_authenticated(actor)
        cur.execute(
            "SELECT 1 FROM similar_impressions WHERE id = %(iid)s AND user_id = %(uid)s",
            {"iid": impression_id, "uid": active.user_id},
        )
        if cur.fetchone() is None:
            raise AppError(404, ErrorCode.NOT_FOUND, "Resource not found.")

    def _had_post_exposure(self, cur, actor_id: UUID, post_id: UUID) -> bool:
        cur.execute(
            """
            SELECT 1 FROM similar_impressions
            WHERE user_id = %(uid)s AND recommended_post_id = %(pid)s
            UNION ALL
            SELECT 1 FROM letter_threads
            WHERE post_id = %(pid)s AND (initiator_id = %(uid)s OR author_id = %(uid)s)
            UNION ALL
            SELECT 1 FROM daily_bottles
            WHERE user_id = %(uid)s AND post_id = %(pid)s
            UNION ALL
            SELECT 1 FROM unsent_pickups
            WHERE user_id = %(uid)s AND post_id = %(pid)s
            LIMIT 1
            """,
            {"uid": actor_id, "pid": post_id},
        )
        return cur.fetchone() is not None

    def authorize_thread_create(self, cur, actor: Actor | None, post_id: UUID) -> UUID:
        """POST /posts/{id}/threads: M✓, cannot reply own post, Rule 3 visibility, not blocked."""
        verified = self.require_email_verified(actor)
        cur.execute(
            """
            SELECT p.user_id AS author_id, p.status::text AS post_status, u.status::text AS author_status
            FROM posts p
            JOIN users u ON u.id = p.user_id
            WHERE p.id = %(pid)s
            """,
            {"pid": post_id},
        )
        row = cur.fetchone()
        if row is None:
            raise AppError(404, ErrorCode.NOT_FOUND, "Resource not found.")
        if row["author_id"] == verified.user_id:
            raise AppError(403, ErrorCode.CANNOT_REPLY_OWN_POST, "Cannot reply to your own post.")
        if row["post_status"] != "published" or row["author_status"] != "active":
            raise AppError(404, ErrorCode.NOT_FOUND, "Resource not found.")
        if not self._had_post_exposure(cur, verified.user_id, post_id):
            raise AppError(404, ErrorCode.NOT_FOUND, "Resource not found.")
        self.ensure_not_blocked(cur, verified.user_id, row["author_id"])
        return row["author_id"]

    def _first_letter_delivered(self, cur, thread_id: UUID) -> bool:
        cur.execute(
            """
            SELECT 1 FROM letter_messages
            WHERE thread_id = %(tid)s AND seq = 1 AND status = 'delivered'
            LIMIT 1
            """,
            {"tid": thread_id},
        )
        return cur.fetchone() is not None

    def authorize_thread_participant(
        self,
        cur,
        actor: Actor | None,
        thread_id: UUID,
        *,
        for_update: bool = False,
        require_first_delivered_for_author: bool = True,
    ) -> dict:
        """Verify caller is initiator or author; hide thread from author until letter #1 is delivered."""
        active = self.require_authenticated(actor)
        lock = " FOR UPDATE" if for_update else ""
        cur.execute(
            f"""
            SELECT id, post_id, initiator_id, author_id, status::text AS status,
                   max_letters, closed_by, accepted_at, closed_at, expires_at, created_at,
                   initiator_extend_requested, author_extend_requested, thread_kind
            FROM letter_threads
            WHERE id = %(tid)s{lock}
            """,
            {"tid": thread_id},
        )
        row = cur.fetchone()
        if row is None or active.user_id not in (row["initiator_id"], row["author_id"]):
            raise AppError(404, ErrorCode.NOT_FOUND, "Resource not found.")

        is_author = active.user_id == row["author_id"]
        if is_author and require_first_delivered_for_author and not self._first_letter_delivered(cur, thread_id):
            raise AppError(404, ErrorCode.NOT_FOUND, "Resource not found.")

        row = dict(row)
        row["role"] = "author" if is_author else "initiator"
        row["counterparty_id"] = row["initiator_id"] if is_author else row["author_id"]
        return row

    def authorize_thread_author_action(
        self,
        cur,
        actor: Actor | None,
        thread_id: UUID,
        *,
        require_first_delivered: bool = True,
    ) -> dict:
        """Authorize author-only thread actions (accept / decline)."""
        row = self.authorize_thread_participant(
            cur,
            actor,
            thread_id,
            for_update=True,
            require_first_delivered_for_author=False,
        )
        if row["role"] != "author":
            raise AppError(403, ErrorCode.FORBIDDEN, "Only the post author can perform this action.")
        if row["status"] == "blocked" or self.is_blocked(cur, row["initiator_id"], row["author_id"]):
            raise AppError(403, ErrorCode.ACTION_NOT_ALLOWED, "This action is not allowed.")
        if row["status"] != "pending":
            raise AppError(409, ErrorCode.THREAD_NOT_PENDING, "Thread is not pending.")
        if require_first_delivered and not self._first_letter_delivered(cur, thread_id):
            raise AppError(409, ErrorCode.FIRST_LETTER_NOT_DELIVERED, "The first letter has not been delivered yet.")
        return row

    def authorize_thread_message_send(self, cur, actor: Actor | None, thread_id: UUID) -> dict:
        """Authorize POST /threads/{id}/messages: M✓ participant, not blocked, thread open."""
        verified = self.require_email_verified(actor)
        row = self.authorize_thread_participant(
            cur,
            verified,
            thread_id,
            for_update=True,
            require_first_delivered_for_author=True,
        )
        # Blocked check runs before THREAD_NOT_OPEN so blocked users always get 403 ACTION_NOT_ALLOWED.
        if row["status"] == "blocked" or self.is_blocked(cur, row["initiator_id"], row["author_id"]):
            raise AppError(403, ErrorCode.ACTION_NOT_ALLOWED, "This action is not allowed.")
        if row["status"] != "active":
            raise AppError(409, ErrorCode.THREAD_NOT_OPEN, "Thread is not open for new messages.")
        return row

    def authorize_thread_extend(self, cur, actor: Actor | None, thread_id: UUID, *, max_cap: int = 18) -> dict:
        """Authorize POST /threads/{id}/extend: M✓ participant, not blocked, active or naturally auto-closed at limit."""
        verified = self.require_email_verified(actor)
        row = self.authorize_thread_participant(
            cur,
            verified,
            thread_id,
            for_update=True,
            require_first_delivered_for_author=True,
        )
        if row["status"] == "blocked" or self.is_blocked(cur, row["initiator_id"], row["author_id"]):
            raise AppError(403, ErrorCode.ACTION_NOT_ALLOWED, "This action is not allowed.")
        if int(row["max_letters"]) >= max_cap:
            raise AppError(409, ErrorCode.THREAD_LIMIT_REACHED, "Maximum thread extension cap reached.")
        if row["status"] == "active":
            return row
        if row["status"] == "closed" and row["closed_by"] is None:
            cur.execute(
                "SELECT COALESCE(max(seq), 0) AS max_seq FROM letter_messages WHERE thread_id = %(tid)s",
                {"tid": thread_id},
            )
            max_seq = int(cur.fetchone()["max_seq"])
            if max_seq >= int(row["max_letters"]):
                return row
        raise AppError(409, ErrorCode.THREAD_NOT_OPEN, "Thread cannot be extended.")

    def authorize_capsule_owner(self, cur, actor: Actor | None, capsule_id: UUID) -> dict:
        """Authorize GET/DELETE on a private time capsule: only the owner can access (404 otherwise)."""
        active = self.require_authenticated(actor)
        cur.execute(
            """
            SELECT id, user_id, title, content, delay_days, deliver_at, opened_at, created_at
            FROM time_capsules
            WHERE id = %(cid)s AND user_id = %(uid)s
            """,
            {"cid": capsule_id, "uid": active.user_id},
        )
        row = cur.fetchone()
        if row is None:
            raise AppError(404, ErrorCode.NOT_FOUND, "Resource not found.")
        return dict(row)

    def authorize_door_participant(
        self,
        cur,
        actor: Actor | None,
        session_id: UUID,
        *,
        for_update: bool = False,
    ) -> dict:
        """Authorize access to a 3 Blind Doors session: participant only (404 otherwise)."""
        active = self.require_authenticated(actor)
        lock = " FOR UPDATE" if for_update else ""
        cur.execute(
            f"""
            SELECT id, mood_tag, prompt_set_key, user_a, user_b, status,
                   current_round, a_want_continue, b_want_continue,
                   converted_thread_id, expires_at, created_at, updated_at
            FROM blind_door_sessions
            WHERE id = %(sid)s{lock}
            """,
            {"sid": session_id},
        )
        row = cur.fetchone()
        if row is None or active.user_id not in (row["user_a"], row["user_b"]):
            raise AppError(404, ErrorCode.NOT_FOUND, "Resource not found.")
        data = dict(row)
        is_a = active.user_id == row["user_a"]
        data["slot"] = "a" if is_a else "b"
        data["partner_id"] = row["user_b"] if is_a else row["user_a"]
        return data

    def authorize_message_read(self, cur, actor: Actor | None, thread_id: UUID, message_id: UUID) -> None:
        """Authorize POST /threads/{id}/messages/{mid}/read: caller must be recipient of delivered message."""
        active = self.require_authenticated(actor)
        row = self.authorize_thread_participant(cur, active, thread_id, require_first_delivered_for_author=True)
        cur.execute(
            """
            SELECT 1 FROM letter_messages
            WHERE id = %(mid)s
              AND thread_id = %(tid)s
              AND sender_id <> %(uid)s
              AND status = 'delivered'
            """,
            {"mid": message_id, "tid": row["id"], "uid": active.user_id},
        )
        if cur.fetchone() is None:
            raise AppError(404, ErrorCode.NOT_FOUND, "Resource not found.")

    def require_csrf(self, actor: Actor, provided_csrf_token: str | None, secret_key: str) -> None:
        if not verify_csrf_token(
            provided_csrf_token,
            str(actor.session_id),
            actor.session_token_hash,
            secret_key,
        ):
            raise AppError(403, ErrorCode.FORBIDDEN, "Missing or invalid X-CSRF-Token header.")

    def is_blocked(self, cur, user_a: UUID, user_b: UUID) -> bool:
        cur.execute(
            """
            SELECT 1 FROM blocked_pairs
            WHERE user_a = %(user_a)s AND user_b = %(user_b)s
            LIMIT 1
            """,
            {"user_a": user_a, "user_b": user_b},
        )
        return cur.fetchone() is not None

    def ensure_not_blocked(self, cur, user_a: UUID, user_b: UUID) -> None:
        if self.is_blocked(cur, user_a, user_b):
            # Generic 403 ACTION_NOT_ALLOWED — never reveal that a block exists.
            raise AppError(403, ErrorCode.ACTION_NOT_ALLOWED, "This action is not allowed.")

    def _find_rule3_other_post_author(self, cur, actor_id: UUID, post_id: UUID) -> UUID | None:
        cur.execute(_RULE_3_OTHER_POST_SQL, {"actor_id": actor_id, "post_id": post_id})
        row = cur.fetchone()
        return row["author_id"] if row is not None else None

    def authorize_post_read(self, cur, actor: Actor | None, post_id: UUID) -> PostReadDecision:
        active = self.require_authenticated(actor)
        cur.execute(
            "SELECT user_id FROM posts WHERE id = %(post_id)s",
            {"post_id": post_id},
        )
        row = cur.fetchone()
        if row is None:
            raise AppError(404, ErrorCode.NOT_FOUND, "Resource not found.")

        if row["user_id"] == active.user_id:
            return PostReadDecision(is_owner=True)

        author_id = self._find_rule3_other_post_author(cur, active.user_id, post_id)
        if author_id is None:
            raise AppError(404, ErrorCode.NOT_FOUND, "Resource not found.")
        return PostReadDecision(is_owner=False)

    def authorize_post_owner(self, cur, actor: Actor | None, post_id: UUID) -> PostOwnerRecord:
        active = self.require_authenticated(actor)
        cur.execute(
            """
            SELECT id, status FROM posts
            WHERE id = %(post_id)s AND user_id = %(user_id)s
            """,
            {"post_id": post_id, "user_id": active.user_id},
        )
        row = cur.fetchone()
        if row is None:
            raise AppError(404, ErrorCode.NOT_FOUND, "Resource not found.")
        return PostOwnerRecord(post_id=row["id"], status=row["status"])

    def authorize_post_block_author(self, cur, actor: Actor | None, post_id: UUID) -> UUID:
        """Authorize POST /posts/{id}/block-author (M✓ + Rule 3 visibility).

        Returns the target author's user_id strictly for internal DB writes;
        routes MUST NOT expose this ID in any response.
        """
        verified = self.require_email_verified(actor)
        author_id = self._find_rule3_other_post_author(cur, verified.user_id, post_id)
        if author_id is None:
            raise AppError(404, ErrorCode.NOT_FOUND, "Resource not found.")
        return author_id

    def authorize_session_owner(self, cur, actor: Actor | None, session_id: UUID) -> None:
        active = self.require_authenticated(actor)
        cur.execute(
            """
            SELECT 1 FROM sessions
            WHERE id = %(session_id)s
              AND user_id = %(user_id)s
              AND revoked_at IS NULL
              AND expires_at > now()
            """,
            {"session_id": session_id, "user_id": active.user_id},
        )
        if cur.fetchone() is None:
            raise AppError(404, ErrorCode.NOT_FOUND, "Resource not found.")

    def authorize_report_target(
        self,
        cur,
        actor: Actor | None,
        target_type: ReportTargetType,
        target_id: UUID,
    ) -> ReportTargetResolution:
        """Users may only report content they can actually see (docs/api_spec.md section 9)."""
        active = self.require_authenticated(actor)

        if target_type == ReportTargetType.post:
            author_id = self._find_rule3_other_post_author(cur, active.user_id, target_id)
            if author_id is None:
                raise AppError(404, ErrorCode.NOT_FOUND, "Resource not found.")
            return ReportTargetResolution(target_post_id=target_id)

        if target_type == ReportTargetType.message:
            cur.execute(
                """
                SELECT 1
                FROM letter_messages m
                JOIN letter_threads t ON t.id = m.thread_id
                WHERE m.id = %(message_id)s
                  AND m.status = 'delivered'
                  AND m.sender_id <> %(actor_id)s
                  AND (t.initiator_id = %(actor_id)s OR t.author_id = %(actor_id)s)
                """,
                {"message_id": target_id, "actor_id": active.user_id},
            )
            if cur.fetchone() is None:
                raise AppError(404, ErrorCode.NOT_FOUND, "Resource not found.")
            return ReportTargetResolution(target_message_id=target_id)

        # Regular users cannot discover or address other users by user_id.
        raise AppError(404, ErrorCode.NOT_FOUND, "Resource not found.")

