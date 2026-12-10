"""CLI moderation queue tool for closed beta manual review.

Usage:
    PYTHONPATH=backend python -m app.scripts.review_queue --as <staff_email>

Features:
- Strictly restricted to active users with role `moderator` or `admin`.
- Displays cases ordered by priority DESC, created_at ASC (oldest first).
- Uses the exact same `moderation_service` & state machine as `/api/v1/moderation/*`:
  - `a` (approve): post -> `published` + enqueues `embed_post`; message -> `scheduled` (keeps `deliver_at`).
  - `r` (reject): post/message -> `rejected` (or `removed` if post is `crisis`).
  - `e` (escalate): case -> `escalated`.
  - `s` (skip): move to next case without changing status.
  - `q` (quit): exit cleanly.
- Enforces `CONFLICT_OF_INTEREST` (staff cannot resolve their own content).
- Records `audit_logs` for every view (`mod.view_content`) and decision (`mod.resolve_case` / `mod.escalate_case`)
  with metadata `{"via": "cli"}`.
- NEVER prints email addresses or nicknames.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import sys
from typing import Callable
from uuid import UUID

from app.config import get_settings
from app.core.errors import AppError
from app.core.moderation_service import (
    escalate_case_service,
    get_case_detail_service,
    resolve_case_service,
)
from app.core.policy import Actor, PolicyService
from app.db.pool import Database
from app.schemas.moderation import (
    CaseResolution,
    ModerationCaseDetailResponse,
    ModerationTargetMessage,
    ModerationTargetPost,
)

CLI_AUDIT_META = {"via": "cli"}


def _load_staff_actor(db: Database, staff_email: str) -> Actor:
    """Resolve active moderator/admin by email without echoing PII in errors."""
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, role::text AS role, status::text AS status,
                       email_verified_at, mfa_enabled
                FROM users
                WHERE email = %(email)s
                """,
                {"email": staff_email.strip()},
            )
            row = cur.fetchone()

    if row is None or row["status"] != "active" or row["role"] not in ("moderator", "admin"):
        raise PermissionError("Unauthorized: requires an active moderator or admin account.")

    return Actor(
        user_id=row["id"],
        email="",
        nickname="",
        role=row["role"],
        status=row["status"],
        email_verified=row["email_verified_at"] is not None,
        mfa_enabled=bool(row["mfa_enabled"]),
        session_id=UUID(int=0),
        session_token_hash="",
        mfa_verified_at=datetime.now(timezone.utc),
    )


def _fetch_pending_case_ids(db: Database, *, role: str) -> list[UUID]:
    statuses = ("open", "escalated") if role == "admin" else ("open",)
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id
                FROM moderation_cases
                WHERE status::text = ANY(%(statuses)s)
                ORDER BY priority DESC, created_at ASC, id ASC
                """,
                {"statuses": list(statuses)},
            )
            return [row["id"] for row in cur.fetchall()]


def _extract_rule_hits(detail: ModerationCaseDetailResponse) -> list[str]:
    if not detail.ai:
        return []
    latest = detail.ai[0].result_json or {}
    hits = latest.get("rule_hits")
    if isinstance(hits, list):
        return [str(h) for h in hits]
    return []


def _format_case_card(detail: ModerationCaseDetailResponse, index: int, total: int) -> str:
    case = detail.case
    rule_hits = _extract_rule_hits(detail)
    hits_text = ", ".join(rule_hits) if rule_hits else "(không có)"

    if isinstance(detail.target, ModerationTargetPost):
        kind_label = f"post/{detail.target.type} (status={detail.target.status})"
        content_body = detail.target.content
    elif isinstance(detail.target, ModerationTargetMessage):
        kind_label = f"message/seq={detail.target.seq} (status={detail.target.status})"
        content_body = detail.target.content
    else:
        kind_label = case.target_type
        content_body = "(không có nội dung văn bản)"

    lines = [
        "=" * 72,
        f"[{index}/{total}] Case: {case.id}",
        f"Loại      : {kind_label}",
        f"Priority  : {case.priority} | Status: {case.status.value} | Created: {case.created_at.isoformat()}",
        f"Rule hits : {hits_text}",
        "-" * 72,
        content_body,
        "-" * 72,
    ]
    return "\n".join(lines)


def run_review_queue(
    db: Database,
    *,
    staff_email: str,
    secret_key: str,
    input_fn: Callable[[str], str] = input,
    output_fn: Callable[[str], None] = print,
) -> dict[str, int]:
    """Interactive CLI review loop. Returns action counters."""
    actor = _load_staff_actor(db, staff_email)
    policy = PolicyService()

    case_ids = _fetch_pending_case_ids(db, role=actor.role)
    summary = {
        "viewed": 0,
        "approved": 0,
        "rejected": 0,
        "escalated": 0,
        "skipped": 0,
        "blocked": 0,
    }

    if not case_ids:
        output_fn("Hàng đợi duyệt hiện đang trống.")
        return summary

    output_fn(f"Tìm thấy {len(case_ids)} case chờ duyệt (role={actor.role}).")
    total = len(case_ids)

    for idx, case_id in enumerate(case_ids, start=1):
        try:
            detail = get_case_detail_service(
                db,
                case_id=case_id,
                actor=actor,
                secret_key=secret_key,
                extra_audit_metadata=CLI_AUDIT_META,
            )
        except AppError as exc:
            output_fn(f"[SKIP] {exc.code.value}: {exc.message}")
            continue

        summary["viewed"] += 1
        output_fn(_format_case_card(detail, idx, total))

        while True:
            try:
                raw = input_fn("Chọn [a=approve, r=reject, e=escalate, s=skip, q=thoát]: ")
            except EOFError:
                raw = "q"
            choice = raw.strip().lower()
            if choice in ("a", "r", "e", "s", "q"):
                break
            output_fn("Phím không hợp lệ. Vui lòng nhập a, r, e, s hoặc q.")

        if choice == "q":
            output_fn("Đã thoát hàng đợi duyệt.")
            break
        if choice == "s":
            summary["skipped"] += 1
            output_fn("-> Đã bỏ qua case này.")
            continue

        try:
            if choice == "a":
                resolve_case_service(
                    db,
                    case_id=case_id,
                    actor=actor,
                    policy=policy,
                    resolution=CaseResolution.approved,
                    note="Approved via CLI review_queue",
                    extra_audit_metadata=CLI_AUDIT_META,
                )
                summary["approved"] += 1
                output_fn("-> Đã DUYỆT (approved).")
            elif choice == "r":
                is_crisis_post = (
                    isinstance(detail.target, ModerationTargetPost)
                    and detail.target.status == "crisis"
                )
                res = CaseResolution.removed if is_crisis_post else CaseResolution.rejected
                resolve_case_service(
                    db,
                    case_id=case_id,
                    actor=actor,
                    policy=policy,
                    resolution=res,
                    note="Rejected via CLI review_queue",
                    extra_audit_metadata=CLI_AUDIT_META,
                )
                summary["rejected"] += 1
                output_fn(f"-> Đã TỪ CHỐI ({res.value}).")
            elif choice == "e":
                escalate_case_service(
                    db,
                    case_id=case_id,
                    actor=actor,
                    note="Escalated via CLI review_queue",
                    extra_audit_metadata=CLI_AUDIT_META,
                )
                summary["escalated"] += 1
                output_fn("-> Đã CHUYỂN LÊN ADMIN (escalated).")
        except AppError as exc:
            summary["blocked"] += 1
            output_fn(f"[BLOCKED] {exc.code.value}: {exc.message}")

    output_fn(
        "Tổng kết phiên: "
        f"viewed={summary['viewed']} approved={summary['approved']} "
        f"rejected={summary['rejected']} escalated={summary['escalated']} "
        f"skipped={summary['skipped']} blocked={summary['blocked']}"
    )
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Interactive CLI moderation queue for AFTERHOURS closed beta.",
    )
    parser.add_argument(
        "--as",
        dest="staff_email",
        required=True,
        help="Email of active moderator or admin account performing the review.",
    )
    parser.add_argument(
        "--database-url",
        default=None,
        help="Override DATABASE_URL.",
    )
    args = parser.parse_args(argv)

    settings = get_settings()
    db = Database(args.database_url or settings.database_url)
    db.open()
    try:
        run_review_queue(
            db,
            staff_email=args.staff_email,
            secret_key=settings.secret_key,
        )
    except PermissionError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

