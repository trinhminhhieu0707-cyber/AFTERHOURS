"""CLI tool for manual email verification in closed beta (`EMAIL_PROVIDER=manual`).

Usage:
    PYTHONPATH=backend python -m app.scripts.verify_user --as <admin_email> --pending
    PYTHONPATH=backend python -m app.scripts.verify_user --as <admin_email> --email <user_email>
    PYTHONPATH=backend python -m app.scripts.verify_user --as <admin_email> --all-pending

Features:
- Strictly requires an active `admin` account.
- `--pending`: lists unverified accounts with short internal ID, email, signup timestamp, and invite used.
- `--email` / `--all-pending`: asks confirmation before mutating, marks `email_verified_at`,
  invalidates open `email_verify` tokens, and writes `audit_logs` (`admin.manual_verify_email`, `via='cli'`).
"""
from __future__ import annotations

import argparse
import sys
from typing import Any, Callable
from uuid import UUID

from app.config import get_settings
from app.core.audit import write_audit_log
from app.db.pool import Database
from app.scripts.invites import require_active_admin_id


def list_pending_users(db: Database, *, admin_email: str) -> list[dict[str, Any]]:
    """Return all non-deleted accounts waiting for email verification."""
    require_active_admin_id(db, admin_email)
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT u.id, u.email, u.created_at,
                       u.invited_by_code_id, ic.label AS invite_label
                FROM users u
                LEFT JOIN invite_codes ic ON ic.id = u.invited_by_code_id
                WHERE u.email_verified_at IS NULL
                  AND u.status <> 'deleted'
                ORDER BY u.created_at ASC, u.id ASC
                """
            )
            rows = cur.fetchall()
    return [
        {
            "id": r["id"],
            "short_id": str(r["id"])[:8],
            "email": r["email"],
            "created_at": r["created_at"],
            "invited_by_code_id": r["invited_by_code_id"],
            "invite_label": r["invite_label"],
        }
        for r in rows
    ]


def _format_invite_ref(code_id: UUID | None, label: str | None) -> str:
    if code_id is None:
        return "-"
    short = str(code_id)[:8]
    return f"{short} ({label})" if label else short


def run_verify_pending_list(
    db: Database,
    *,
    admin_email: str,
    output_fn: Callable[[str], None] = print,
) -> list[dict[str, Any]]:
    pending = list_pending_users(db, admin_email=admin_email)
    if not pending:
        output_fn("Không có tài khoản nào đang chờ xác minh email.")
        return pending

    output_fn(f"{'ID':<10}  {'EMAIL':<32}  {'REGISTERED_AT':<28}  {'INVITE'}")
    for row in pending:
        inv_ref = _format_invite_ref(row["invited_by_code_id"], row["invite_label"])
        output_fn(f"{row['short_id']:<10}  {row['email']:<32}  {row['created_at'].isoformat():<28}  {inv_ref}")
    return pending


def _confirm(prompt: str, input_fn: Callable[[str], str]) -> bool:
    try:
        answer = input_fn(prompt).strip().lower()
    except EOFError:
        return False
    return answer in ("y", "yes")


def verify_single_user(
    db: Database,
    *,
    admin_email: str,
    target_email: str,
    input_fn: Callable[[str], str] = input,
    output_fn: Callable[[str], None] = print,
) -> bool:
    admin_id = require_active_admin_id(db, admin_email)

    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, email, status::text AS status, email_verified_at
                FROM users
                WHERE email = %(email)s
                """,
                {"email": target_email.strip()},
            )
            row = cur.fetchone()

    if row is None or row["status"] == "deleted":
        output_fn("Không tìm thấy tài khoản phù hợp.")
        return False
    if row["email_verified_at"] is not None:
        output_fn(f"Tài khoản {str(row['id'])[:8]} ({row['email']}) đã được xác minh trước đó.")
        return False

    if not _confirm(
        f"Xác nhận xác minh email cho {str(row['id'])[:8]} ({row['email']})? [y/N]: ",
        input_fn,
    ):
        output_fn("Đã hủy thao tác.")
        return False

    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE users
                SET email_verified_at = COALESCE(email_verified_at, now())
                WHERE id = %(uid)s AND email_verified_at IS NULL
                RETURNING id
                """,
                {"uid": row["id"]},
            )
            updated = cur.fetchone()
            if updated is None:
                conn.rollback()
                output_fn("Tài khoản đã được xác minh trước đó.")
                return False

            cur.execute(
                """
                UPDATE auth_tokens
                SET used_at = now()
                WHERE user_id = %(uid)s AND type = 'email_verify' AND used_at IS NULL
                """,
                {"uid": row["id"]},
            )
            write_audit_log(
                cur,
                actor_id=admin_id,
                action="admin.manual_verify_email",
                resource_type="user",
                resource_id=row["id"],
                metadata={"via": "cli", "mode": "single"},
            )
        conn.commit()

    output_fn(f"Đã xác minh email cho tài khoản {str(row['id'])[:8]} ({row['email']}).")
    return True


def verify_all_pending_users(
    db: Database,
    *,
    admin_email: str,
    input_fn: Callable[[str], str] = input,
    output_fn: Callable[[str], None] = print,
) -> int:
    admin_id = require_active_admin_id(db, admin_email)
    pending = list_pending_users(db, admin_email=admin_email)
    if not pending:
        output_fn("Không có tài khoản nào đang chờ xác minh email.")
        return 0

    if not _confirm(
        f"Xác nhận xác minh email cho toàn bộ {len(pending)} tài khoản đang chờ? [y/N]: ",
        input_fn,
    ):
        output_fn("Đã hủy thao tác.")
        return 0

    verified_count = 0
    with db.connection() as conn:
        with conn.cursor() as cur:
            for item in pending:
                uid = item["id"]
                cur.execute(
                    """
                    UPDATE users
                    SET email_verified_at = COALESCE(email_verified_at, now())
                    WHERE id = %(uid)s AND email_verified_at IS NULL AND status <> 'deleted'
                    RETURNING id
                    """,
                    {"uid": uid},
                )
                if cur.fetchone() is None:
                    continue
                cur.execute(
                    """
                    UPDATE auth_tokens
                    SET used_at = now()
                    WHERE user_id = %(uid)s AND type = 'email_verify' AND used_at IS NULL
                    """,
                    {"uid": uid},
                )
                write_audit_log(
                    cur,
                    actor_id=admin_id,
                    action="admin.manual_verify_email",
                    resource_type="user",
                    resource_id=uid,
                    metadata={"via": "cli", "mode": "all_pending"},
                )
                verified_count += 1
        conn.commit()

    output_fn(f"Đã xác minh email cho {verified_count} tài khoản.")
    return verified_count


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Manually verify user emails during AFTERHOURS closed beta (admin only).",
    )
    parser.add_argument("--as", dest="admin_email", required=True, help="Active admin email.")
    parser.add_argument("--database-url", default=None, help="Override DATABASE_URL.")

    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--pending", action="store_true", help="List unverified accounts.")
    group.add_argument("--email", dest="target_email", default=None, help="Verify a single user email.")
    group.add_argument("--all-pending", action="store_true", help="Verify all currently pending users.")

    args = parser.parse_args(argv)
    settings = get_settings()
    db = Database(args.database_url or settings.database_url)
    db.open()
    try:
        if args.pending:
            run_verify_pending_list(db, admin_email=args.admin_email)
        elif args.target_email:
            ok = verify_single_user(db, admin_email=args.admin_email, target_email=args.target_email)
            if not ok:
                return 1
        elif args.all_pending:
            verify_all_pending_users(db, admin_email=args.admin_email)
    except PermissionError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

