"""Delayed letter delivery and thread expiry background services (FOR UPDATE SKIP LOCKED)."""
from __future__ import annotations

from datetime import timedelta

from app.core.clock import Clock, SystemClock
from app.core.state_machine import validate_message_transition, validate_thread_transition
from app.db.pool import Database


def deliver_due_letters(
    db: Database,
    *,
    clock: Clock | None = None,
    pending_ttl_days: int = 7,
    idle_ttl_days: int = 30,
    batch_size: int = 100,
) -> dict[str, int]:
    """Deliver scheduled letters whose deliver_at <= clock.now().

    Idempotent and concurrency-safe via SELECT ... FOR UPDATE SKIP LOCKED.
    Re-checks before delivery:
    - thread is still open ('pending' or 'active')
    - participants are not in blocked_pairs
    - sender account is still 'active'
    If any check fails, cancels the letter instead of delivering it.
    If the delivered letter reaches thread.max_letters, auto-closes the thread.
    """
    clk = clock or SystemClock()
    now = clk.now()
    delivered_count = 0
    cancelled_count = 0

    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT m.id AS message_id,
                       m.thread_id,
                       m.sender_id,
                       m.seq,
                       t.status::text AS thread_status,
                       t.initiator_id,
                       t.author_id,
                       t.max_letters,
                       u.status::text AS sender_status,
                       EXISTS (
                           SELECT 1 FROM blocked_pairs bp
                           WHERE bp.user_a = t.initiator_id AND bp.user_b = t.author_id
                       ) AS is_blocked
                FROM letter_messages m
                JOIN letter_threads t ON t.id = m.thread_id
                JOIN users u ON u.id = m.sender_id
                WHERE m.status = 'scheduled'
                  AND m.deliver_at <= %(now)s
                ORDER BY m.deliver_at ASC, m.created_at ASC
                FOR UPDATE OF m SKIP LOCKED
                LIMIT %(limit)s
                """,
                {"now": now, "limit": batch_size},
            )
            rows = cur.fetchall()

            for row in rows:
                mid = row["message_id"]
                tid = row["thread_id"]
                thread_open = row["thread_status"] in ("pending", "active")
                sender_active = row["sender_status"] == "active"
                blocked = bool(row["is_blocked"])

                if not thread_open or not sender_active or blocked:
                    validate_message_transition("scheduled", "cancelled")
                    cur.execute(
                        "UPDATE letter_messages SET status = 'cancelled' WHERE id = %(mid)s",
                        {"mid": mid},
                    )
                    cancelled_count += 1
                    continue

                validate_message_transition("scheduled", "delivered")
                cur.execute(
                    """
                    UPDATE letter_messages
                    SET status = 'delivered', delivered_at = %(now)s
                    WHERE id = %(mid)s
                    """,
                    {"mid": mid, "now": now},
                )
                delivered_count += 1

                if int(row["seq"]) >= int(row["max_letters"]):
                    validate_thread_transition(row["thread_status"], "closed")
                    cur.execute(
                        """
                        UPDATE letter_threads
                        SET status = 'closed', closed_at = %(now)s
                        WHERE id = %(tid)s
                        """,
                        {"tid": tid, "now": now},
                    )
                elif row["thread_status"] == "pending" and int(row["seq"]) == 1:
                    cur.execute(
                        """
                        UPDATE letter_threads
                        SET expires_at = %(exp)s
                        WHERE id = %(tid)s
                        """,
                        {"tid": tid, "exp": now + timedelta(days=pending_ttl_days)},
                    )
                elif row["thread_status"] == "active":
                    cur.execute(
                        """
                        UPDATE letter_threads
                        SET expires_at = %(exp)s
                        WHERE id = %(tid)s
                        """,
                        {"tid": tid, "exp": now + timedelta(days=idle_ttl_days)},
                    )
        conn.commit()

    return {"delivered": delivered_count, "cancelled": cancelled_count}


def expire_stale_threads(
    db: Database,
    *,
    clock: Clock | None = None,
    pending_ttl_days: int = 7,
    idle_ttl_days: int = 30,
    batch_size: int = 100,
) -> dict[str, int]:
    """Expire stale threads and cancel any in-flight messages.

    - pending threads past 7 days -> declined
    - active threads idle past 30 days -> closed
    """
    clk = clock or SystemClock()
    now = clk.now()
    declined_count = 0
    closed_count = 0

    with db.connection() as conn:
        with conn.cursor() as cur:
            # 1. Pending threads expired (> pending_ttl_days).
            cur.execute(
                """
                SELECT id
                FROM letter_threads
                WHERE status = 'pending'
                  AND COALESCE(expires_at, created_at + make_interval(days => %(days)s)) <= %(now)s
                FOR UPDATE SKIP LOCKED
                LIMIT %(limit)s
                """,
                {"days": pending_ttl_days, "now": now, "limit": batch_size},
            )
            pending_ids = [r["id"] for r in cur.fetchall()]
            for tid in pending_ids:
                validate_thread_transition("pending", "declined")
                cur.execute(
                    """
                    UPDATE letter_messages
                    SET status = 'cancelled'
                    WHERE thread_id = %(tid)s AND status IN ('pending', 'scheduled', 'in_review')
                    """,
                    {"tid": tid},
                )
                cur.execute(
                    """
                    UPDATE letter_threads
                    SET status = 'declined', closed_at = %(now)s
                    WHERE id = %(tid)s
                    """,
                    {"tid": tid, "now": now},
                )
                declined_count += 1

            # 2. Active threads idle past idle_ttl_days.
            cur.execute(
                """
                SELECT id
                FROM letter_threads
                WHERE status = 'active'
                  AND COALESCE(expires_at, COALESCE(accepted_at, created_at) + make_interval(days => %(days)s)) <= %(now)s
                FOR UPDATE SKIP LOCKED
                LIMIT %(limit)s
                """,
                {"days": idle_ttl_days, "now": now, "limit": batch_size},
            )
            active_ids = [r["id"] for r in cur.fetchall()]
            for tid in active_ids:
                validate_thread_transition("active", "closed")
                cur.execute(
                    """
                    UPDATE letter_messages
                    SET status = 'cancelled'
                    WHERE thread_id = %(tid)s AND status IN ('pending', 'scheduled', 'in_review')
                    """,
                    {"tid": tid},
                )
                cur.execute(
                    """
                    UPDATE letter_threads
                    SET status = 'closed', closed_at = %(now)s
                    WHERE id = %(tid)s
                    """,
                    {"tid": tid, "now": now},
                )
                closed_count += 1

            # 3. Expire stale 3 Blind Doors sessions past expires_at.
            cur.execute(
                """
                UPDATE blind_door_sessions
                SET status = 'expired', updated_at = %(now)s
                WHERE status IN ('waiting_match', 'active')
                  AND expires_at <= %(now)s
                """,
                {"now": now},
            )
        conn.commit()

    return {"declined": declined_count, "closed": closed_count}

