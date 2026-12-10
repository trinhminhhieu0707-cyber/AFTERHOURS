"""CLI management tool for closed-beta invite codes (admin-only).

Usage:
    PYTHONPATH=backend python -m app.scripts.invites create --as <admin_email> [--count 1] [--max-uses 1] [--expires-days 14] [--label batch-1]
    PYTHONPATH=backend python -m app.scripts.invites list --as <admin_email>
    PYTHONPATH=backend python -m app.scripts.invites revoke --as <admin_email> --id <invite_uuid>

Security notes:
- Plaintext invite codes (`AH-XXXX-XXXX`) are printed ONCE on creation and NEVER stored in DB or audit_logs.
- `--label` MUST NOT contain recipient emails or real names (preserved across account anonymization).
"""
from __future__ import annotations

import argparse
import sys
from datetime import datetime
from typing import Callable
from uuid import UUID

from app.config import get_settings
from app.core.invites import create_invite_codes, list_invite_codes, revoke_invite_code
from app.db.pool import Database


def require_active_admin_id(db: Database, admin_email: str) -> UUID:
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, role::text AS role, status::text AS status
                FROM users
                WHERE email = %(email)s
                """,
                {"email": admin_email.strip()},
            )
            row = cur.fetchone()
    if row is None or row["status"] != "active" or row["role"] != "admin":
        raise PermissionError("Unauthorized: requires an active admin account.")
    return row["id"]


def run_invites_create(
    db: Database,
    *,
    admin_email: str,
    count: int = 1,
    max_uses: int = 1,
    expires_days: int | None = None,
    label: str | None = None,
    now: datetime | None = None,
    output_fn: Callable[[str], None] = print,
) -> list[dict]:
    admin_id = require_active_admin_id(db, admin_email)
    created = create_invite_codes(
        db,
        admin_id=admin_id,
        count=count,
        max_uses=max_uses,
        expires_days=expires_days,
        label=label,
        now=now,
        via="cli",
    )
    output_fn(
        f"Đã tạo {len(created)} mã mời (max_uses={max_uses}, expires_days={expires_days}, label={label or '-'})."
    )
    output_fn("LƯU Ý: Mã mời chỉ hiển thị MỘT LẦN (DB chỉ lưu hash). Không ghi email/tên người nhận vào label.")
    for item in created:
        exp_str = item["expires_at"].isoformat() if item["expires_at"] else "không hết hạn"
        output_fn(f"  {item['code']}  (id={str(item['id'])[:8]}, expires={exp_str})")
    return created


def run_invites_list(
    db: Database,
    *,
    admin_email: str,
    now: datetime | None = None,
    output_fn: Callable[[str], None] = print,
) -> list[dict]:
    require_active_admin_id(db, admin_email)
    items = list_invite_codes(db, now=now)
    if not items:
        output_fn("Chưa có mã mời nào.")
        return items
    output_fn(f"{'ID':<36}  {'STATUS':<10}  {'USES':<7}  {'LABEL':<20}  {'EXPIRES_AT'}")
    for item in items:
        uses = f"{item['used_count']}/{item['max_uses']}"
        exp = item["expires_at"].isoformat() if item["expires_at"] else "-"
        lbl = item["label"] or "-"
        output_fn(f"{str(item['id']):<36}  {item['status']:<10}  {uses:<7}  {lbl:<20}  {exp}")
    return items


def run_invites_revoke(
    db: Database,
    *,
    admin_email: str,
    invite_id: UUID,
    output_fn: Callable[[str], None] = print,
) -> bool:
    admin_id = require_active_admin_id(db, admin_email)
    ok = revoke_invite_code(db, admin_id=admin_id, invite_id=invite_id, via="cli")
    if ok:
        output_fn(f"Đã thu hồi mã mời id={invite_id}.")
    else:
        output_fn(f"Không tìm thấy mã mời id={invite_id}.")
    return ok


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Manage AFTERHOURS closed-beta invite codes (admin only).")
    parser.add_argument("--database-url", default=None, help="Override DATABASE_URL.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_create = sub.add_parser("create", help="Generate new invite codes (AH-XXXX-XXXX).")
    p_create.add_argument("--as", dest="admin_email", required=True, help="Active admin email.")
    p_create.add_argument("--count", type=int, default=1, help="Number of invite codes to generate (default: 1).")
    p_create.add_argument("--max-uses", type=int, default=1, help="Max registrations per code (default: 1).")
    p_create.add_argument("--expires-days", type=int, default=None, help="Optional expiration in days.")
    p_create.add_argument("--label", default=None, help="Non-PII batch label (NO email or recipient name).")

    p_list = sub.add_parser("list", help="List invite codes and usage status.")
    p_list.add_argument("--as", dest="admin_email", required=True, help="Active admin email.")

    p_revoke = sub.add_parser("revoke", help="Revoke an invite code by UUID.")
    p_revoke.add_argument("--as", dest="admin_email", required=True, help="Active admin email.")
    p_revoke.add_argument("--id", dest="invite_id", required=True, help="Invite code UUID to revoke.")

    args = parser.parse_args(argv)
    settings = get_settings()
    db = Database(args.database_url or settings.database_url)
    db.open()
    try:
        if args.command == "create":
            run_invites_create(
                db,
                admin_email=args.admin_email,
                count=args.count,
                max_uses=args.max_uses,
                expires_days=args.expires_days,
                label=args.label,
            )
        elif args.command == "list":
            run_invites_list(db, admin_email=args.admin_email)
        elif args.command == "revoke":
            ok = run_invites_revoke(db, admin_email=args.admin_email, invite_id=UUID(args.invite_id))
            if not ok:
                return 1
    except (PermissionError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

