"""Post and anonymous author-blocking endpoints (docs/api_spec.md section 6 & 7).

Flow for POST /api/v1/posts:
- Default (and ALWAYS in APP_ENV=production): saves as `pending`, enqueues `safety_check` job,
  waits up to SAFETY_SYNC_WAIT_SECONDS (default 5s). Returns 201 if Safety Agent completes in time
  (`published`, `in_review`, or `crisis` with `support` payload), or 202 (`pending`) if >5s.
- Only when DEV_AUTO_PUBLISH=true AND APP_ENV != production: publishes directly for local dev convenience.
- Public reads strictly use view `v_public_posts` so user_id/email are never exposed.
"""
from __future__ import annotations

import re
import threading
import time
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from fastapi.responses import JSONResponse

from app.config import Settings
from app.core.cursor import decode_cursor, encode_cursor
from app.core.dependencies import (
    get_app_settings,
    get_db,
    get_policy,
    get_rate_limiter,
    get_worker,
    require_active_member,
    require_active_member_write,
    require_verified_member_write,
)
from app.core.errors import AppError, error_responses
from app.core.events import EVENT_STORY_CREATED, record_event
from app.core.idempotency import (
    lookup_idempotency,
    normalize_idempotency_key,
    save_idempotency,
)
from app.core.jobs import JOB_SAFETY_CHECK
from app.core.night_post_office import compute_night_window, resolve_unsent_recipient_label
from app.core.nightly_prompts import PROMPT_BY_KEY, resolve_prompt_question
from app.core.policy import Actor, PolicyService
from app.core.rate_limit import RATE_LIMIT_POST_CREATE, RateLimiter
from app.core.safety_service import enqueue_post_safety_job
from app.core.state_machine import validate_post_transition
from app.core.support_resources import load_support_payload
from app.db.pool import Database
from app.schemas.common import ErrorCode
from app.schemas.post import (
    CreatePostRequest,
    PostDetailResponse,
    PostMineItem,
    PostMineListResponse,
    PostOwnerResponse,
    PostPublicAuthor,
    PostPublicResponse,
    PostStatus,
    PostTopicSummary,
    PostType,
    ResonanceKind,
    UnsentRecipientTag,
)
from app.schemas.profile import SupportResourcesResponse
from app.worker import JobWorker

router = APIRouter(prefix="/posts", tags=["posts"])

_WHITESPACE_RE = re.compile(r"\s+")
_EXCERPT_MAX_LEN = 160
_IDEMPOTENCY_CREATE_POST = "POST /api/v1/posts"


def _make_excerpt(content: str) -> str:
    compact = _WHITESPACE_RE.sub(" ", content).strip()
    if len(compact) <= _EXCERPT_MAX_LEN:
        return compact
    return compact[: _EXCERPT_MAX_LEN - 1].rstrip() + "…"


def _topic_from_row(row: dict) -> PostTopicSummary | None:
    if row.get("topic_id") is None:
        return None
    return PostTopicSummary(
        id=row["topic_id"],
        slug=row["topic_slug"],
        name=row["topic_name"],
    )


def _fetch_owner_post_response(
    cur,
    *,
    post_id: UUID,
    user_id: UUID,
    settings: Settings,
) -> PostOwnerResponse:
    cur.execute(
        """
        SELECT p.id, p.type::text AS type, p.content, p.topic_id,
               t.slug AS topic_slug, t.name AS topic_name,
               p.is_anonymous, p.status::text AS status,
               p.created_at, p.published_at, p.prompt_key,
               p.unsent_recipient, p.allow_proxy_reply,
               (
                   SELECT (ar.result_json->>'support_recommended')::boolean
                   FROM ai_results ar
                   WHERE ar.target_post_id = p.id AND ar.task_type = 'safety'
                   ORDER BY ar.created_at DESC
                   LIMIT 1
               ) AS support_recommended,
               ARRAY(
                   SELECT DISTINCT r.kind
                   FROM resonances r
                   WHERE r.post_id = p.id
                   ORDER BY r.kind
               ) AS resonance_moods
        FROM posts p
        LEFT JOIN topics t ON t.id = p.topic_id
        WHERE p.id = %(post_id)s AND p.user_id = %(user_id)s
        """,
        {"post_id": post_id, "user_id": user_id},
    )
    row = cur.fetchone()
    needs_support = row["status"] == "crisis" or bool(row.get("support_recommended"))
    support = (
        load_support_payload(settings.resolved_support_resources_path)
        if needs_support
        else None
    )
    moods = [ResonanceKind(m) for m in (row.get("resonance_moods") or []) if m in ResonanceKind._value2member_map_]
    unsent_tag = UnsentRecipientTag(row["unsent_recipient"]) if row.get("unsent_recipient") else None
    return PostOwnerResponse(
        id=row["id"],
        type=PostType(row["type"]),
        content=row["content"],
        topic=_topic_from_row(row),
        is_anonymous=bool(row["is_anonymous"]),
        status=PostStatus(row["status"]),
        created_at=row["created_at"],
        published_at=row["published_at"],
        support=support,
        prompt_key=row["prompt_key"],
        prompt_question=resolve_prompt_question(row["prompt_key"]),
        unsent_recipient=unsent_tag,
        unsent_recipient_label=resolve_unsent_recipient_label(row.get("unsent_recipient")),
        allow_proxy_reply=bool(row.get("allow_proxy_reply")),
        resonance_moods_received=moods,
    )


def _wait_for_safety_result(
    db: Database,
    worker: JobWorker,
    post_id: UUID,
    *,
    wait_seconds: float,
    inline_worker: bool,
) -> None:
    """Wait up to wait_seconds (default 5s) for safety_check to finish."""
    if wait_seconds <= 0:
        return

    if inline_worker:
        done_event = threading.Event()

        def _run() -> None:
            try:
                worker.run_once(
                    job_types=(JOB_SAFETY_CHECK,),
                    idempotency_key=f"safety_check:post:{post_id}",
                )
            finally:
                done_event.set()

        t = threading.Thread(target=_run, daemon=True)
        t.start()
        done_event.wait(timeout=wait_seconds)
        return

    # External worker mode: poll DB until status leaves 'pending' or deadline expires.
    deadline = time.monotonic() + wait_seconds
    while time.monotonic() < deadline:
        with db.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT status::text AS status FROM posts WHERE id = %(post_id)s",
                    {"post_id": post_id},
                )
                row = cur.fetchone()
        if row is None or row["status"] != "pending":
            return
        time.sleep(min(0.05, max(0.0, deadline - time.monotonic())))


@router.post(
    "",
    status_code=201,
    response_model=PostOwnerResponse,
    summary="Create a new story or letter",
    responses={
        202: {
            "model": PostOwnerResponse,
            "description": "Post saved as pending (safety check exceeded 5s wait window)",
        },
        **error_responses(
            400,
            401,
            403,
            429,
            descriptions={
                400: "VALIDATION_ERROR",
                403: "ACCOUNT_RESTRICTED, EMAIL_NOT_VERIFIED, or invalid CSRF",
                429: "RATE_LIMITED",
            },
        ),
    },
)
def create_post(
    body: CreatePostRequest,
    request: Request,
    actor: Annotated[Actor, Depends(require_verified_member_write)],
    db: Annotated[Database, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    rate_limiter: Annotated[RateLimiter, Depends(get_rate_limiter)],
    worker: Annotated[JobWorker, Depends(get_worker)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> PostOwnerResponse | JSONResponse:
    idem_key = normalize_idempotency_key(idempotency_key)

    if idem_key is not None:
        with db.connection() as conn:
            with conn.cursor() as cur:
                cached = lookup_idempotency(
                    cur,
                    user_id=actor.user_id,
                    endpoint=_IDEMPOTENCY_CREATE_POST,
                    key=idem_key,
                    ttl_hours=settings.idempotency_ttl_hours,
                )
            conn.commit()
        if cached is not None:
            return JSONResponse(status_code=cached.status_code, content=cached.body)

    rate_limiter.check(f"post_create:{actor.user_id}", *RATE_LIMIT_POST_CREATE)

    prompt_key = body.prompt_key.strip() if body.prompt_key and body.prompt_key.strip() else None
    if prompt_key is not None and prompt_key not in PROMPT_BY_KEY:
        raise AppError(400, ErrorCode.VALIDATION_ERROR, "Invalid prompt_key.")

    unsent_recipient = body.unsent_recipient.value if body.unsent_recipient is not None else None
    allow_proxy_reply = bool(body.allow_proxy_reply) if unsent_recipient is not None else False
    effective_type = PostType.letter.value if unsent_recipient is not None else body.type.value
    night_win = compute_night_window(
        request.app.state.clock.now(),
        night_gate_enabled=settings.night_gate_enabled,
        open_hour=settings.night_open_hour,
        close_hour=settings.night_close_hour,
    )

    with db.connection() as conn:
        with conn.cursor() as cur:
            if body.topic_id is not None:
                cur.execute(
                    "SELECT id FROM topics WHERE id = %(topic_id)s",
                    {"topic_id": body.topic_id},
                )
                if cur.fetchone() is None:
                    raise AppError(400, ErrorCode.VALIDATION_ERROR, "Invalid topic_id.")

            # Always save pending + enqueue safety_check job (no auto-publish bypass).
            cur.execute(
                """
                INSERT INTO posts (
                    user_id, type, content, topic_id, is_anonymous,
                    prompt_key, unsent_recipient, allow_proxy_reply, status, published_at
                )
                VALUES (
                    %(user_id)s, %(type)s::post_type, %(content)s, %(topic_id)s, %(is_anonymous)s,
                    %(prompt_key)s, %(unsent_recipient)s, %(allow_proxy_reply)s, 'pending', NULL
                )
                RETURNING id
                """,
                {
                    "user_id": actor.user_id,
                    "type": effective_type,
                    "content": body.content,
                    "topic_id": body.topic_id,
                    "is_anonymous": body.is_anonymous,
                    "prompt_key": prompt_key,
                    "unsent_recipient": unsent_recipient,
                    "allow_proxy_reply": allow_proxy_reply,
                },
            )
            post_id = cur.fetchone()["id"]
            record_event(
                cur,
                user_id=actor.user_id,
                event_type=EVENT_STORY_CREATED,
                payload={"post_id": str(post_id), "type": body.type.value, "is_anonymous": body.is_anonymous},
                created_at=request.app.state.clock.now(),
            )
            if settings.safety_mode == "manual_review":
                request.app.state.safety_service.apply_manual_review_post(
                    cur, post_id=post_id, content=body.content
                )
            else:
                enqueue_post_safety_job(cur, post_id)
        conn.commit()

    if settings.safety_mode != "manual_review":
        _wait_for_safety_result(
            db,
            worker,
            post_id,
            wait_seconds=settings.safety_sync_wait_seconds,
            inline_worker=settings.safety_inline_worker,
        )

    with db.connection() as conn:
        with conn.cursor() as cur:
            result = _fetch_owner_post_response(
                cur, post_id=post_id, user_id=actor.user_id, settings=settings
            )
            result = result.model_copy(update={"queued_for_night": night_win.soft_curfew_active})
            http_status = 202 if result.status == PostStatus.pending else 201
            if idem_key is not None:
                save_idempotency(
                    cur,
                    user_id=actor.user_id,
                    endpoint=_IDEMPOTENCY_CREATE_POST,
                    key=idem_key,
                    status_code=http_status,
                    body=result.model_dump(mode="json"),
                )
        conn.commit()

    if http_status == 202:
        return JSONResponse(status_code=202, content=result.model_dump(mode="json"))
    return result


@router.get(
    "/mine",
    status_code=200,
    response_model=PostMineListResponse,
    summary="List the current user's own posts",
    responses=error_responses(400, 401, 403, 429),
)
def list_my_posts(
    actor: Annotated[Actor, Depends(require_active_member)],
    db: Annotated[Database, Depends(get_db)],
    status: PostStatus | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=50),
    cursor: str | None = Query(default=None),
) -> PostMineListResponse:
    conditions = ["user_id = %(user_id)s", "is_door_anchor = false"]
    params: dict[str, object] = {"user_id": actor.user_id, "fetch_limit": limit + 1}

    if status is not None:
        conditions.append("status = %(status)s::post_status")
        params["status"] = status.value

    if cursor is not None:
        cursor_ts, cursor_id = decode_cursor(cursor)
        conditions.append("(created_at, id) < (%(cursor_ts)s, %(cursor_id)s)")
        params["cursor_ts"] = cursor_ts
        params["cursor_id"] = cursor_id

    sql = f"""
        SELECT id, type::text AS type, status::text AS status, content, unsent_recipient, created_at, published_at
        FROM posts
        WHERE {' AND '.join(conditions)}
        ORDER BY created_at DESC, id DESC
        LIMIT %(fetch_limit)s
    """
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            rows = cur.fetchall()

    has_more = len(rows) > limit
    page_rows = rows[:limit]
    next_cursor = (
        encode_cursor(page_rows[-1]["created_at"], page_rows[-1]["id"])
        if has_more and page_rows
        else None
    )

    return PostMineListResponse(
        items=[
            PostMineItem(
                id=r["id"],
                type=PostType(r["type"]),
                status=PostStatus(r["status"]),
                excerpt=_make_excerpt(r["content"]),
                unsent_recipient_label=resolve_unsent_recipient_label(r.get("unsent_recipient")),
                created_at=r["created_at"],
                published_at=r["published_at"],
            )
            for r in page_rows
        ],
        next_cursor=next_cursor,
    )


@router.get(
    "/{post_id}",
    status_code=200,
    response_model=PostDetailResponse,
    summary="Read a post (owner or exposed via Rule 3)",
    responses=error_responses(401, 403, 404, 429),
)
def get_post(
    post_id: UUID,
    actor: Annotated[Actor, Depends(require_active_member)],
    policy: Annotated[PolicyService, Depends(get_policy)],
    db: Annotated[Database, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> PostDetailResponse:
    with db.connection() as conn:
        with conn.cursor() as cur:
            decision = policy.authorize_post_read(cur, actor, post_id)

            if decision.is_owner:
                return _fetch_owner_post_response(
                    cur, post_id=post_id, user_id=actor.user_id, settings=settings
                )

            # Non-owner: strictly query view v_public_posts (no user_id, anonymous author -> NULL).
            cur.execute(
                """
                SELECT vp.id, vp.type::text AS type, vp.content, vp.topic_id,
                       t.slug AS topic_slug, t.name AS topic_name,
                       vp.published_at, vp.author_nickname, vp.prompt_key,
                       vp.unsent_recipient, vp.allow_proxy_reply,
                       (
                           SELECT r.kind FROM resonances r
                           WHERE r.post_id = vp.id AND r.user_id = %(actor_id)s
                           LIMIT 1
                       ) AS my_resonance_kind
                FROM v_public_posts vp
                LEFT JOIN topics t ON t.id = vp.topic_id
                WHERE vp.id = %(post_id)s
                """,
                {"post_id": post_id, "actor_id": actor.user_id},
            )
            row = cur.fetchone()
            if row is None:
                raise AppError(404, ErrorCode.NOT_FOUND, "Resource not found.")

            author = (
                PostPublicAuthor(nickname=row["author_nickname"])
                if row["author_nickname"] is not None
                else None
            )
            my_kind = ResonanceKind(row["my_resonance_kind"]) if row["my_resonance_kind"] else None
            unsent_tag = UnsentRecipientTag(row["unsent_recipient"]) if row.get("unsent_recipient") else None
            return PostPublicResponse(
                id=row["id"],
                type=PostType(row["type"]),
                content=row["content"],
                topic=_topic_from_row(row),
                published_at=row["published_at"],
                author=author,
                resonated_by_me=my_kind is not None,
                my_resonance_kind=my_kind,
                prompt_question=resolve_prompt_question(row["prompt_key"]),
                unsent_recipient=unsent_tag,
                unsent_recipient_label=resolve_unsent_recipient_label(row.get("unsent_recipient")),
                allow_proxy_reply=bool(row.get("allow_proxy_reply")),
            )


@router.delete(
    "/{post_id}",
    status_code=204,
    summary="Remove the current user's own post",
    responses=error_responses(
        401,
        403,
        404,
        409,
        429,
        descriptions={
            404: "NOT_FOUND",
            409: "POST_ALREADY_REMOVED",
        },
    ),
)
def delete_post(
    post_id: UUID,
    actor: Annotated[Actor, Depends(require_active_member_write)],
    policy: Annotated[PolicyService, Depends(get_policy)],
    db: Annotated[Database, Depends(get_db)],
) -> Response:
    with db.connection() as conn:
        with conn.cursor() as cur:
            owned = policy.authorize_post_owner(cur, actor, post_id)
            if owned.status == "removed":
                raise AppError(409, ErrorCode.POST_ALREADY_REMOVED, "Post has already been removed.")

            if owned.status in ("published", "in_review", "crisis"):
                validate_post_transition(owned.status, "removed")

            cur.execute(
                """
                UPDATE posts
                SET status = 'removed', removed_at = now()
                WHERE id = %(post_id)s
                """,
                {"post_id": post_id},
            )

            # Per api_spec.md section 6: pending threads -> declined and undelivered letters -> cancelled.
            # Active threads remain open.
            cur.execute(
                """
                UPDATE letter_messages
                SET status = 'cancelled'
                WHERE status IN ('pending', 'scheduled', 'in_review')
                  AND thread_id IN (
                      SELECT id FROM letter_threads
                      WHERE post_id = %(post_id)s AND status = 'pending'
                  )
                """,
                {"post_id": post_id},
            )
            cur.execute(
                """
                UPDATE letter_threads
                SET status = 'declined', closed_at = now(), closed_by = %(actor_id)s
                WHERE post_id = %(post_id)s AND status = 'pending'
                """,
                {"post_id": post_id, "actor_id": actor.user_id},
            )
        conn.commit()
    return Response(status_code=204)


@router.post(
    "/{post_id}/block-author",
    status_code=204,
    summary="Anonymously block the author of a post viewable under Rule 3",
    responses=error_responses(401, 403, 404, 429),
)
def block_post_author(
    post_id: UUID,
    actor: Annotated[Actor, Depends(require_verified_member_write)],
    policy: Annotated[PolicyService, Depends(get_policy)],
    db: Annotated[Database, Depends(get_db)],
) -> Response:
    with db.connection() as conn:
        with conn.cursor() as cur:
            target_author_id = policy.authorize_post_block_author(cur, actor, post_id)

            cur.execute(
                """
                INSERT INTO blocks (blocker_id, blocked_id)
                VALUES (%(blocker_id)s, %(blocked_id)s)
                ON CONFLICT (blocker_id, blocked_id) DO NOTHING
                """,
                {"blocker_id": actor.user_id, "blocked_id": target_author_id},
            )

            # Per api_spec.md section 3 & 001_init.sql Appendix A:
            # open threads between the two users become 'blocked' and undelivered messages become 'cancelled'.
            cur.execute(
                """
                UPDATE letter_messages
                SET status = 'cancelled'
                WHERE status IN ('pending', 'scheduled', 'in_review')
                  AND thread_id IN (
                      SELECT id FROM letter_threads
                      WHERE status IN ('pending', 'active')
                        AND (
                            (initiator_id = %(u1)s AND author_id = %(u2)s)
                            OR (initiator_id = %(u2)s AND author_id = %(u1)s)
                        )
                  )
                """,
                {"u1": actor.user_id, "u2": target_author_id},
            )
            cur.execute(
                """
                UPDATE letter_threads
                SET status = 'blocked', closed_at = now(), closed_by = %(u1)s
                WHERE status IN ('pending', 'active')
                  AND (
                      (initiator_id = %(u1)s AND author_id = %(u2)s)
                      OR (initiator_id = %(u2)s AND author_id = %(u1)s)
                  )
                """,
                {"u1": actor.user_id, "u2": target_author_id},
            )
            cur.execute(
                """
                UPDATE blind_door_sessions
                SET status = 'blocked', updated_at = now()
                WHERE status IN ('waiting_match', 'active', 'completed')
                  AND (
                      (user_a = %(u1)s AND user_b = %(u2)s)
                      OR (user_a = %(u2)s AND user_b = %(u1)s)
                  )
                """,
                {"u1": actor.user_id, "u2": target_author_id},
            )
        conn.commit()
    return Response(status_code=204)
