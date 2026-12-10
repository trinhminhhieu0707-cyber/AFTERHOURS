"""Delayed letter thread endpoints (/api/v1/posts/{id}/threads & /api/v1/threads/* — docs/api_spec.md 'Thư qua lại').

Strict anonymity and timing guarantees:
- Server assigns `seq` sequentially; never client-provided.
- `pending` threads allow only letter #1 from the initiator.
- Every letter passes Safety Agent before entering `scheduled`.
- `deliver_at = clock.now() + uniform(DELIVERY_DELAY_MIN_MINUTES, DELIVERY_DELAY_MAX_MINUTES)`.
- Counterparty messages are invisible until `status == 'delivered'`.
- Authors only see a thread once letter #1 is `delivered`.
- Counterparty identity is NEVER leaked (only generic labels 'Người viết thư' / 'Tác giả').
"""
from __future__ import annotations

import random
import re
import threading
import time
from datetime import datetime, timedelta
from typing import Annotated
from uuid import UUID

import psycopg
from fastapi import APIRouter, Depends, Header, Query, Request, Response
from fastapi.responses import JSONResponse

from app.config import Settings
from app.core.clock import Clock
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
from app.core.events import EVENT_LETTER_SENT, EVENT_THREAD_CONTINUED, record_event
from app.core.idempotency import (
    lookup_idempotency,
    normalize_idempotency_key,
    save_idempotency,
)
from app.core.jobs import JOB_SAFETY_CHECK
from app.core.night_post_office import resolve_unsent_recipient_label
from app.core.nightly_prompts import resolve_prompt_question
from app.core.policy import Actor, PolicyService
from app.core.rate_limit import (
    RATE_LIMIT_MESSAGE_CREATE,
    RATE_LIMIT_THREAD_CREATE,
    RateLimiter,
)
from app.core.safety_service import enqueue_message_safety_job
from app.core.state_machine import validate_thread_transition
from app.core.support_resources import load_support_payload
from app.db.pool import Database
from app.schemas.common import ErrorCode
from app.schemas.post import (
    PostPublicAuthor,
    PostPublicResponse,
    PostTopicSummary,
    PostType,
    ResonanceKind,
    UnsentRecipientTag,
)
from app.schemas.profile import SupportResourcesResponse
from app.schemas.thread import (
    CreateThreadRequest,
    LetterMessageCreatedResponse,
    MessageStatus,
    ParticipantLabel,
    SendMessageRequest,
    ThreadBrief,
    ThreadCreatedResponse,
    ThreadDetailResponse,
    ThreadExtendResponse,
    ThreadListItem,
    ThreadListResponse,
    ThreadMessageItem,
    ThreadStatus,
    ThreadStatusResponse,
)
from app.worker import JobWorker

router = APIRouter(tags=["threads"])

_WHITESPACE_RE = re.compile(r"\s+")
_EXCERPT_MAX_LEN = 160


def _get_clock(request: Request) -> Clock:
    return request.app.state.clock


def _make_excerpt(content: str) -> str:
    compact = _WHITESPACE_RE.sub(" ", content).strip()
    if len(compact) <= _EXCERPT_MAX_LEN:
        return compact
    return compact[: _EXCERPT_MAX_LEN - 1].rstrip() + "…"


def _random_deliver_at(now: datetime, settings: Settings, *, is_active_reply: bool = False) -> datetime:
    if is_active_reply:
        min_sec = settings.active_delivery_delay_min_minutes * 60
        max_sec = max(min_sec, settings.active_delivery_delay_max_minutes * 60)
    else:
        min_sec = settings.delivery_delay_min_minutes * 60
        max_sec = max(min_sec, settings.delivery_delay_max_minutes * 60)
    delay_sec = random.uniform(min_sec, max_sec)
    return now + timedelta(seconds=delay_sec)


def _label_for_role(role: str) -> ParticipantLabel:
    return "Tác giả" if role == "author" else "Người viết thư"


def _counterparty_label(my_role: str) -> ParticipantLabel:
    return "Người viết thư" if my_role == "author" else "Tác giả"


def _wait_for_message_safety(
    db: Database,
    worker: JobWorker,
    message_id: UUID,
    *,
    wait_seconds: float,
    inline_worker: bool,
) -> None:
    if wait_seconds <= 0:
        return
    if inline_worker:
        done = threading.Event()

        def _run() -> None:
            try:
                worker.run_once(
                    job_types=(JOB_SAFETY_CHECK,),
                    idempotency_key=f"safety_check:message:{message_id}",
                )
            finally:
                done.set()

        t = threading.Thread(target=_run, daemon=True)
        t.start()
        done.wait(timeout=wait_seconds)
        return

    deadline = time.monotonic() + wait_seconds
    while time.monotonic() < deadline:
        with db.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT status::text AS status FROM letter_messages WHERE id = %(mid)s",
                    {"mid": message_id},
                )
                row = cur.fetchone()
        if row is None or row["status"] != "pending":
            return
        time.sleep(min(0.05, max(0.0, deadline - time.monotonic())))


def _load_created_message_dto(cur, message_id: UUID, settings: Settings) -> LetterMessageCreatedResponse:
    cur.execute(
        """
        SELECT m.id, m.seq, m.status::text AS status, m.deliver_at, m.risk_level::text AS risk_level,
               (
                   SELECT (ar.result_json->>'support_recommended')::boolean
                   FROM ai_results ar
                   WHERE ar.target_message_id = m.id AND ar.task_type = 'safety'
                   ORDER BY ar.created_at DESC
                   LIMIT 1
               ) AS support_recommended
        FROM letter_messages m
        WHERE m.id = %(mid)s
        """,
        {"mid": message_id},
    )
    row = cur.fetchone()
    needs_support = row["risk_level"] == "crisis" or bool(row.get("support_recommended"))
    support = (
        load_support_payload(settings.resolved_support_resources_path)
        if needs_support
        else None
    )
    return LetterMessageCreatedResponse(
        id=row["id"],
        seq=int(row["seq"]),
        status=MessageStatus(row["status"]),
        deliver_at=row["deliver_at"],
        support=support,
    )


@router.post(
    "/posts/{post_id}/threads",
    status_code=201,
    response_model=ThreadCreatedResponse,
    summary="Start a delayed letter thread on a post viewable under Rule 3 (sends letter #1)",
    responses=error_responses(
        400,
        401,
        403,
        404,
        409,
        429,
        descriptions={
            403: "CANNOT_REPLY_OWN_POST, ACTION_NOT_ALLOWED, EMAIL_NOT_VERIFIED, or ACCOUNT_RESTRICTED",
            404: "NOT_FOUND",
            409: "THREAD_EXISTS",
            429: "RATE_LIMITED",
        },
    ),
)
def create_thread(
    post_id: UUID,
    body: CreateThreadRequest,
    request: Request,
    actor: Annotated[Actor, Depends(require_verified_member_write)],
    policy: Annotated[PolicyService, Depends(get_policy)],
    db: Annotated[Database, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    rate_limiter: Annotated[RateLimiter, Depends(get_rate_limiter)],
    worker: Annotated[JobWorker, Depends(get_worker)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> ThreadCreatedResponse | JSONResponse:
    idem_key = normalize_idempotency_key(idempotency_key)
    endpoint_key = f"POST /api/v1/posts/{post_id}/threads"
    if idem_key is not None:
        with db.connection() as conn:
            with conn.cursor() as cur:
                cached = lookup_idempotency(
                    cur,
                    user_id=actor.user_id,
                    endpoint=endpoint_key,
                    key=idem_key,
                    ttl_hours=settings.idempotency_ttl_hours,
                )
            conn.commit()
        if cached is not None:
            return JSONResponse(status_code=cached.status_code, content=cached.body)

    rate_limiter.check(f"thread_create:{actor.user_id}", *RATE_LIMIT_THREAD_CREATE)
    now = _get_clock(request).now()
    deliver_at = _random_deliver_at(now, settings)
    expires_at = now + timedelta(days=settings.thread_pending_ttl_days)

    try:
        with db.connection() as conn:
            with conn.cursor() as cur:
                author_id = policy.authorize_thread_create(cur, actor, post_id)
                cur.execute(
                    "SELECT unsent_recipient, allow_proxy_reply FROM posts WHERE id = %(pid)s",
                    {"pid": post_id},
                )
                p_meta = cur.fetchone()
                thread_kind = (
                    "unsent_proxy"
                    if p_meta and p_meta["unsent_recipient"] and p_meta["allow_proxy_reply"]
                    else "standard"
                )

                cur.execute(
                    """
                    INSERT INTO letter_threads (
                        post_id, initiator_id, author_id, status, max_letters,
                        expires_at, created_at, thread_kind
                    )
                    VALUES (
                        %(pid)s, %(init_id)s, %(author_id)s, 'pending', %(max_letters)s,
                        %(expires_at)s, %(now)s, %(thread_kind)s
                    )
                    RETURNING id
                    """,
                    {
                        "pid": post_id,
                        "init_id": actor.user_id,
                        "author_id": author_id,
                        "max_letters": settings.thread_max_letters,
                        "expires_at": expires_at,
                        "now": now,
                        "thread_kind": thread_kind,
                    },
                )
                thread_id = cur.fetchone()["id"]

                cur.execute(
                    """
                    INSERT INTO letter_messages (thread_id, sender_id, seq, content, status, deliver_at, created_at)
                    VALUES (%(tid)s, %(sender_id)s, 1, %(content)s, 'pending', %(deliver_at)s, %(now)s)
                    RETURNING id
                    """,
                    {
                        "tid": thread_id,
                        "sender_id": actor.user_id,
                        "content": body.content,
                        "deliver_at": deliver_at,
                        "now": now,
                    },
                )
                message_id = cur.fetchone()["id"]
                if settings.safety_mode == "manual_review":
                    request.app.state.safety_service.apply_manual_review_message(
                        cur, message_id=message_id, content=body.content
                    )
                else:
                    enqueue_message_safety_job(cur, message_id)
                record_event(
                    cur,
                    user_id=actor.user_id,
                    event_type=EVENT_LETTER_SENT,
                    payload={"thread_id": str(thread_id), "seq": 1},
                    created_at=now,
                )
            conn.commit()
    except psycopg.errors.UniqueViolation as exc:
        raise AppError(409, ErrorCode.THREAD_EXISTS, "A thread already exists for this post.") from exc

    if settings.safety_mode != "manual_review":
        _wait_for_message_safety(
            db,
            worker,
            message_id,
            wait_seconds=settings.safety_sync_wait_seconds,
            inline_worker=settings.safety_inline_worker,
        )

    with db.connection() as conn:
        with conn.cursor() as cur:
            msg_dto = _load_created_message_dto(cur, message_id, settings)
            result = ThreadCreatedResponse(
                thread=ThreadBrief(id=thread_id, status=ThreadStatus.pending),
                message=msg_dto,
            )
            if idem_key is not None:
                save_idempotency(
                    cur,
                    user_id=actor.user_id,
                    endpoint=endpoint_key,
                    key=idem_key,
                    status_code=201,
                    body=result.model_dump(mode="json"),
                )
        conn.commit()

    return result


@router.get(
    "/threads",
    status_code=200,
    response_model=ThreadListResponse,
    summary="List caller's letter threads (authors only see threads after letter #1 is delivered)",
    responses=error_responses(400, 401, 403, 429),
)
def list_threads(
    actor: Annotated[Actor, Depends(require_active_member)],
    db: Annotated[Database, Depends(get_db)],
    status: ThreadStatus | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=50),
    cursor: str | None = Query(default=None),
) -> ThreadListResponse:
    conditions = [
        """(
            t.initiator_id = %(uid)s
            OR (
                t.author_id = %(uid)s
                AND EXISTS (
                    SELECT 1 FROM letter_messages m1
                    WHERE m1.thread_id = t.id AND m1.seq = 1 AND m1.status = 'delivered'
                )
            )
        )"""
    ]
    params: dict[str, object] = {"uid": actor.user_id, "fetch_limit": limit + 1}

    if status is not None:
        conditions.append("t.status = %(status)s::thread_status")
        params["status"] = status.value

    if cursor is not None:
        c_ts, c_id = decode_cursor(cursor)
        conditions.append("(COALESCE(last_del.last_delivered_at, t.created_at), t.id) < (%(c_ts)s, %(c_id)s)")
        params["c_ts"] = c_ts
        params["c_id"] = c_id

    sql = f"""
        SELECT t.id,
               t.status::text AS status,
               t.thread_kind,
               CASE WHEN t.author_id = %(uid)s THEN 'author' ELSE 'initiator' END AS role,
               p.content AS post_content,
               last_del.last_delivered_at,
               COALESCE(last_del.last_delivered_at, t.created_at) AS sort_ts,
               (
                   SELECT count(*)
                   FROM letter_messages um
                   WHERE um.thread_id = t.id
                     AND um.status = 'delivered'
                     AND um.sender_id <> %(uid)s
                     AND um.read_at IS NULL
               ) AS unread_count
        FROM letter_threads t
        JOIN posts p ON p.id = t.post_id
        LEFT JOIN LATERAL (
            SELECT max(dm.delivered_at) AS last_delivered_at
            FROM letter_messages dm
            WHERE dm.thread_id = t.id AND dm.status = 'delivered'
        ) last_del ON true
        WHERE {' AND '.join(conditions)}
        ORDER BY sort_ts DESC, t.id DESC
        LIMIT %(fetch_limit)s
    """
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            rows = cur.fetchall()

    has_more = len(rows) > limit
    page = rows[:limit]
    next_cursor = (
        encode_cursor(page[-1]["sort_ts"], page[-1]["id"])
        if has_more and page
        else None
    )
    return ThreadListResponse(
        items=[
            ThreadListItem(
                id=r["id"],
                status=ThreadStatus(r["status"]),
                role=r["role"],
                thread_kind=r.get("thread_kind") or "standard",
                counterparty_label=_counterparty_label(r["role"]),
                post_excerpt=_make_excerpt(r["post_content"]),
                last_delivered_at=r["last_delivered_at"],
                unread_count=int(r["unread_count"]),
            )
            for r in page
        ],
        next_cursor=next_cursor,
    )


@router.get(
    "/threads/{thread_id}",
    status_code=200,
    response_model=ThreadDetailResponse,
    summary="Read a letter thread (counterparty letters hidden until delivered; no counterparty identity)",
    responses=error_responses(401, 403, 404, 429),
)
def get_thread_detail(
    thread_id: UUID,
    actor: Annotated[Actor, Depends(require_active_member)],
    policy: Annotated[PolicyService, Depends(get_policy)],
    db: Annotated[Database, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> ThreadDetailResponse:
    with db.connection() as conn:
        with conn.cursor() as cur:
            t_row = policy.authorize_thread_participant(cur, actor, thread_id)

            # Hydrate post anonymously: never expose user_id/email; nickname only if post is not anonymous.
            cur.execute(
                """
                SELECT p.id, p.type::text AS type, p.content, p.topic_id,
                       t.slug AS topic_slug, t.name AS topic_name,
                       COALESCE(p.published_at, p.created_at) AS published_at,
                       p.prompt_key, p.unsent_recipient, p.allow_proxy_reply,
                       CASE WHEN p.is_anonymous THEN NULL ELSE pr.nickname END AS author_nickname,
                       (
                           SELECT r.kind FROM resonances r
                           WHERE r.post_id = p.id AND r.user_id = %(uid)s
                           LIMIT 1
                       ) AS my_resonance_kind
                FROM posts p
                JOIN profiles pr ON pr.user_id = p.user_id
                LEFT JOIN topics t ON t.id = p.topic_id
                WHERE p.id = %(pid)s
                """,
                {"pid": t_row["post_id"], "uid": actor.user_id},
            )
            p_row = cur.fetchone()
            topic = (
                PostTopicSummary(id=p_row["topic_id"], slug=p_row["topic_slug"], name=p_row["topic_name"])
                if p_row["topic_id"] is not None
                else None
            )
            my_kind = ResonanceKind(p_row["my_resonance_kind"]) if p_row["my_resonance_kind"] else None
            unsent_tag = UnsentRecipientTag(p_row["unsent_recipient"]) if p_row.get("unsent_recipient") else None
            post_dto = PostPublicResponse(
                id=p_row["id"],
                type=PostType(p_row["type"]),
                content=p_row["content"],
                topic=topic,
                published_at=p_row["published_at"],
                author=PostPublicAuthor(nickname=p_row["author_nickname"]) if p_row["author_nickname"] else None,
                resonated_by_me=my_kind is not None,
                my_resonance_kind=my_kind,
                prompt_question=resolve_prompt_question(p_row["prompt_key"]),
                unsent_recipient=unsent_tag,
                unsent_recipient_label=resolve_unsent_recipient_label(p_row.get("unsent_recipient")),
                allow_proxy_reply=bool(p_row.get("allow_proxy_reply")),
            )

            # Visibility rule: caller sees own letters (all statuses) and counterparty letters ONLY when delivered.
            cur.execute(
                """
                SELECT m.id, m.seq, m.content, m.status::text AS status,
                       m.sender_id, m.risk_level::text AS risk_level,
                       m.deliver_at, m.delivered_at, m.read_at, m.created_at,
                       (
                           SELECT (ar.result_json->>'support_recommended')::boolean
                           FROM ai_results ar
                           WHERE ar.target_message_id = m.id AND ar.task_type = 'safety'
                           ORDER BY ar.created_at DESC
                           LIMIT 1
                       ) AS support_recommended
                FROM letter_messages m
                WHERE m.thread_id = %(tid)s
                  AND (m.sender_id = %(uid)s OR m.status = 'delivered')
                ORDER BY m.seq ASC
                """,
                {"tid": thread_id, "uid": actor.user_id},
            )
            m_rows = cur.fetchall()
            cur.execute(
                "SELECT COALESCE(max(seq), 0) AS max_seq FROM letter_messages WHERE thread_id = %(tid)s",
                {"tid": thread_id},
            )
            total_max_seq = int(cur.fetchone()["max_seq"])
            is_blocked_pair = policy.is_blocked(cur, t_row["initiator_id"], t_row["author_id"])

    support_payload = load_support_payload(settings.resolved_support_resources_path)
    messages: list[ThreadMessageItem] = []
    for mr in m_rows:
        is_mine = mr["sender_id"] == actor.user_id
        sender_role = "author" if mr["sender_id"] == t_row["author_id"] else "initiator"
        needs_support = is_mine and (mr["risk_level"] == "crisis" or bool(mr.get("support_recommended")))
        messages.append(
            ThreadMessageItem(
                id=mr["id"],
                seq=int(mr["seq"]),
                content=mr["content"],
                status=MessageStatus(mr["status"]),
                is_mine=is_mine,
                sender_label=_label_for_role(sender_role),
                deliver_at=mr["deliver_at"],
                delivered_at=mr["delivered_at"],
                read_at=mr["read_at"],
                created_at=mr["created_at"],
                support=support_payload if needs_support else None,
            )
        )

    max_letters = int(t_row["max_letters"])
    naturally_completed = (
        t_row["status"] == "closed"
        and t_row.get("closed_by") is None
        and total_max_seq >= max_letters
    )
    is_author = t_row["role"] == "author"
    ext_me = bool(t_row["author_extend_requested"] if is_author else t_row["initiator_extend_requested"])
    ext_other = bool(t_row["initiator_extend_requested"] if is_author else t_row["author_extend_requested"])
    can_extend = (
        not is_blocked_pair
        and max_letters < settings.thread_extend_max_cap
        and (
            (t_row["status"] == "active" and total_max_seq >= max_letters - 1)
            or naturally_completed
        )
    )

    return ThreadDetailResponse(
        id=t_row["id"],
        status=ThreadStatus(t_row["status"]),
        role=t_row["role"],
        thread_kind=t_row.get("thread_kind") or "standard",
        counterparty_label=_counterparty_label(t_row["role"]),
        max_letters=max_letters,
        post=post_dto,
        messages=messages,
        can_request_extend=can_extend,
        extend_requested_by_me=ext_me,
        extend_requested_by_counterparty=ext_other,
        naturally_completed=naturally_completed,
    )


@router.post(
    "/threads/{thread_id}/accept",
    status_code=200,
    response_model=ThreadStatusResponse,
    summary="Author accepts a pending thread after letter #1 is delivered",
    responses=error_responses(
        401,
        403,
        404,
        409,
        429,
        descriptions={
            409: "THREAD_NOT_PENDING or FIRST_LETTER_NOT_DELIVERED",
        },
    ),
)
def accept_thread(
    thread_id: UUID,
    request: Request,
    actor: Annotated[Actor, Depends(require_active_member_write)],
    policy: Annotated[PolicyService, Depends(get_policy)],
    db: Annotated[Database, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> ThreadStatusResponse:
    now = _get_clock(request).now()
    expires_at = now + timedelta(days=settings.thread_idle_ttl_days)

    with db.connection() as conn:
        with conn.cursor() as cur:
            policy.authorize_thread_author_action(cur, actor, thread_id, require_first_delivered=True)
            validate_thread_transition("pending", "active")
            cur.execute(
                """
                UPDATE letter_threads
                SET status = 'active', accepted_at = %(now)s, expires_at = %(exp)s
                WHERE id = %(tid)s
                """,
                {"now": now, "exp": expires_at, "tid": thread_id},
            )
            record_event(
                cur,
                user_id=actor.user_id,
                event_type=EVENT_THREAD_CONTINUED,
                payload={"thread_id": str(thread_id)},
                created_at=now,
            )
        conn.commit()
    return ThreadStatusResponse(status=ThreadStatus.active)


@router.post(
    "/threads/{thread_id}/decline",
    status_code=200,
    response_model=ThreadStatusResponse,
    summary="Author declines a pending thread",
    responses=error_responses(401, 403, 404, 409, 429),
)
def decline_thread(
    thread_id: UUID,
    request: Request,
    actor: Annotated[Actor, Depends(require_active_member_write)],
    policy: Annotated[PolicyService, Depends(get_policy)],
    db: Annotated[Database, Depends(get_db)],
) -> ThreadStatusResponse:
    now = _get_clock(request).now()
    with db.connection() as conn:
        with conn.cursor() as cur:
            policy.authorize_thread_author_action(cur, actor, thread_id, require_first_delivered=True)
            validate_thread_transition("pending", "declined")
            cur.execute(
                """
                UPDATE letter_messages
                SET status = 'cancelled'
                WHERE thread_id = %(tid)s AND status IN ('pending', 'scheduled', 'in_review')
                """,
                {"tid": thread_id},
            )
            cur.execute(
                """
                UPDATE letter_threads
                SET status = 'declined', closed_at = %(now)s, closed_by = %(uid)s
                WHERE id = %(tid)s
                """,
                {"now": now, "uid": actor.user_id, "tid": thread_id},
            )
        conn.commit()
    return ThreadStatusResponse(status=ThreadStatus.declined)


@router.post(
    "/threads/{thread_id}/messages",
    status_code=201,
    response_model=LetterMessageCreatedResponse,
    summary="Send the next delayed letter in an active thread (passes Safety before scheduled)",
    responses=error_responses(
        400,
        401,
        403,
        404,
        409,
        429,
        descriptions={
            403: "ACTION_NOT_ALLOWED, EMAIL_NOT_VERIFIED, or ACCOUNT_RESTRICTED",
            409: "THREAD_NOT_OPEN, MESSAGE_IN_FLIGHT, or THREAD_LIMIT_REACHED",
            429: "RATE_LIMITED",
        },
    ),
)
def send_message(
    thread_id: UUID,
    body: SendMessageRequest,
    request: Request,
    actor: Annotated[Actor, Depends(require_verified_member_write)],
    policy: Annotated[PolicyService, Depends(get_policy)],
    db: Annotated[Database, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    rate_limiter: Annotated[RateLimiter, Depends(get_rate_limiter)],
    worker: Annotated[JobWorker, Depends(get_worker)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> LetterMessageCreatedResponse | JSONResponse:
    idem_key = normalize_idempotency_key(idempotency_key)
    endpoint_key = f"POST /api/v1/threads/{thread_id}/messages"
    if idem_key is not None:
        with db.connection() as conn:
            with conn.cursor() as cur:
                cached = lookup_idempotency(
                    cur,
                    user_id=actor.user_id,
                    endpoint=endpoint_key,
                    key=idem_key,
                    ttl_hours=settings.idempotency_ttl_hours,
                )
            conn.commit()
        if cached is not None:
            return JSONResponse(status_code=cached.status_code, content=cached.body)

    rate_limiter.check(f"message_create:{actor.user_id}", *RATE_LIMIT_MESSAGE_CREATE)
    now = _get_clock(request).now()
    deliver_at = _random_deliver_at(now, settings, is_active_reply=True)

    with db.connection() as conn:
        with conn.cursor() as cur:
            t_row = policy.authorize_thread_message_send(cur, actor, thread_id)

            # Check in-flight letter by this sender (uq_messages_one_inflight).
            cur.execute(
                """
                SELECT 1 FROM letter_messages
                WHERE thread_id = %(tid)s
                  AND sender_id = %(uid)s
                  AND status IN ('pending', 'scheduled', 'in_review')
                LIMIT 1
                """,
                {"tid": thread_id, "uid": actor.user_id},
            )
            if cur.fetchone() is not None:
                raise AppError(
                    409,
                    ErrorCode.MESSAGE_IN_FLIGHT,
                    "You already have a letter in flight in this thread.",
                )

            cur.execute(
                "SELECT COALESCE(max(seq), 0) AS max_seq FROM letter_messages WHERE thread_id = %(tid)s",
                {"tid": thread_id},
            )
            next_seq = int(cur.fetchone()["max_seq"]) + 1
            if next_seq > int(t_row["max_letters"]):
                raise AppError(409, ErrorCode.THREAD_LIMIT_REACHED, "Thread letter limit reached.")

            cur.execute(
                """
                INSERT INTO letter_messages (thread_id, sender_id, seq, content, status, deliver_at, created_at)
                VALUES (%(tid)s, %(uid)s, %(seq)s, %(content)s, 'pending', %(deliver_at)s, %(now)s)
                RETURNING id
                """,
                {
                    "tid": thread_id,
                    "uid": actor.user_id,
                    "seq": next_seq,
                    "content": body.content,
                    "deliver_at": deliver_at,
                    "now": now,
                },
            )
            message_id = cur.fetchone()["id"]
            cur.execute(
                "UPDATE letter_threads SET expires_at = %(exp)s WHERE id = %(tid)s",
                {"exp": now + timedelta(days=settings.thread_idle_ttl_days), "tid": thread_id},
            )
            if settings.safety_mode == "manual_review":
                request.app.state.safety_service.apply_manual_review_message(
                    cur, message_id=message_id, content=body.content
                )
            else:
                enqueue_message_safety_job(cur, message_id)
            record_event(
                cur,
                user_id=actor.user_id,
                event_type=EVENT_LETTER_SENT,
                payload={"thread_id": str(thread_id), "seq": next_seq},
                created_at=now,
            )
        conn.commit()

    if settings.safety_mode != "manual_review":
        _wait_for_message_safety(
            db,
            worker,
            message_id,
            wait_seconds=settings.safety_sync_wait_seconds,
            inline_worker=settings.safety_inline_worker,
        )

    with db.connection() as conn:
        with conn.cursor() as cur:
            result = _load_created_message_dto(cur, message_id, settings)
            if idem_key is not None:
                save_idempotency(
                    cur,
                    user_id=actor.user_id,
                    endpoint=endpoint_key,
                    key=idem_key,
                    status_code=201,
                    body=result.model_dump(mode="json"),
                )
        conn.commit()

    return result


@router.post(
    "/threads/{thread_id}/messages/{message_id}/read",
    status_code=204,
    summary="Mark a delivered letter from the counterparty as read",
    responses=error_responses(401, 403, 404, 429),
)
def mark_message_read(
    thread_id: UUID,
    message_id: UUID,
    request: Request,
    actor: Annotated[Actor, Depends(require_active_member_write)],
    policy: Annotated[PolicyService, Depends(get_policy)],
    db: Annotated[Database, Depends(get_db)],
) -> Response:
    now = _get_clock(request).now()
    with db.connection() as conn:
        with conn.cursor() as cur:
            policy.authorize_message_read(cur, actor, thread_id, message_id)
            cur.execute(
                "UPDATE letter_messages SET read_at = COALESCE(read_at, %(now)s) WHERE id = %(mid)s",
                {"now": now, "mid": message_id},
            )
        conn.commit()
    return Response(status_code=204)


@router.post(
    "/threads/{thread_id}/extend",
    status_code=200,
    response_model=ThreadExtendResponse,
    summary="Request or complete a mutual +6 letter extension on an active or naturally finished thread",
    responses=error_responses(
        401,
        403,
        404,
        409,
        429,
        descriptions={
            403: "ACTION_NOT_ALLOWED, EMAIL_NOT_VERIFIED, or ACCOUNT_RESTRICTED",
            409: "THREAD_NOT_OPEN or THREAD_LIMIT_REACHED",
        },
    ),
)
def extend_thread(
    thread_id: UUID,
    request: Request,
    actor: Annotated[Actor, Depends(require_verified_member_write)],
    policy: Annotated[PolicyService, Depends(get_policy)],
    db: Annotated[Database, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> ThreadExtendResponse:
    now = _get_clock(request).now()
    with db.connection() as conn:
        with conn.cursor() as cur:
            t_row = policy.authorize_thread_extend(
                cur,
                actor,
                thread_id,
                max_cap=settings.thread_extend_max_cap,
            )
            is_author = t_row["role"] == "author"
            init_req = bool(t_row["initiator_extend_requested"]) or (not is_author)
            auth_req = bool(t_row["author_extend_requested"]) or is_author

            if init_req and auth_req:
                new_max = min(
                    settings.thread_extend_max_cap,
                    int(t_row["max_letters"]) + settings.thread_extend_step,
                )
                expires_at = now + timedelta(days=settings.thread_idle_ttl_days)
                cur.execute(
                    """
                    UPDATE letter_threads
                    SET max_letters = %(new_max)s,
                        status = 'active',
                        closed_at = NULL,
                        initiator_extend_requested = false,
                        author_extend_requested = false,
                        expires_at = %(exp)s
                    WHERE id = %(tid)s
                    """,
                    {"new_max": new_max, "exp": expires_at, "tid": thread_id},
                )
                result = ThreadExtendResponse(
                    status=ThreadStatus.active,
                    max_letters=new_max,
                    extended=True,
                    extend_requested_by_me=False,
                    extend_requested_by_counterparty=False,
                )
            else:
                cur.execute(
                    """
                    UPDATE letter_threads
                    SET initiator_extend_requested = %(init_req)s,
                        author_extend_requested = %(auth_req)s
                    WHERE id = %(tid)s
                    """,
                    {"init_req": init_req, "auth_req": auth_req, "tid": thread_id},
                )
                result = ThreadExtendResponse(
                    status=ThreadStatus(t_row["status"]),
                    max_letters=int(t_row["max_letters"]),
                    extended=False,
                    extend_requested_by_me=True,
                    extend_requested_by_counterparty=False,
                )
        conn.commit()
    return result


@router.post(
    "/threads/{thread_id}/close",
    status_code=200,
    response_model=ThreadStatusResponse,
    summary="Close an open letter thread and cancel any undelivered letters",
    responses=error_responses(401, 403, 404, 409, 429),
)
def close_thread(
    thread_id: UUID,
    request: Request,
    actor: Annotated[Actor, Depends(require_active_member_write)],
    policy: Annotated[PolicyService, Depends(get_policy)],
    db: Annotated[Database, Depends(get_db)],
) -> ThreadStatusResponse:
    now = _get_clock(request).now()
    with db.connection() as conn:
        with conn.cursor() as cur:
            t_row = policy.authorize_thread_participant(cur, actor, thread_id, for_update=True)
            if t_row["status"] not in ("pending", "active"):
                raise AppError(409, ErrorCode.THREAD_NOT_OPEN, "Thread is not open.")
            validate_thread_transition(t_row["status"], "closed")
            cur.execute(
                """
                UPDATE letter_messages
                SET status = 'cancelled'
                WHERE thread_id = %(tid)s AND status IN ('pending', 'scheduled', 'in_review')
                """,
                {"tid": thread_id},
            )
            cur.execute(
                """
                UPDATE letter_threads
                SET status = 'closed', closed_at = %(now)s, closed_by = %(uid)s
                WHERE id = %(tid)s
                """,
                {"now": now, "uid": actor.user_id, "tid": thread_id},
            )
        conn.commit()
    return ThreadStatusResponse(status=ThreadStatus.closed)


@router.post(
    "/threads/{thread_id}/block",
    status_code=204,
    summary="Anonymously block the counterparty in a thread and cancel all in-flight letters",
    responses=error_responses(401, 403, 404, 429),
)
def block_thread_counterparty(
    thread_id: UUID,
    request: Request,
    actor: Annotated[Actor, Depends(require_active_member_write)],
    policy: Annotated[PolicyService, Depends(get_policy)],
    db: Annotated[Database, Depends(get_db)],
) -> Response:
    now = _get_clock(request).now()
    with db.connection() as conn:
        with conn.cursor() as cur:
            t_row = policy.authorize_thread_participant(cur, actor, thread_id, for_update=True)
            counterparty_id = t_row["counterparty_id"]

            cur.execute(
                """
                INSERT INTO blocks (blocker_id, blocked_id)
                VALUES (%(blocker)s, %(blocked)s)
                ON CONFLICT (blocker_id, blocked_id) DO NOTHING
                """,
                {"blocker": actor.user_id, "blocked": counterparty_id},
            )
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
                {"u1": actor.user_id, "u2": counterparty_id},
            )
            cur.execute(
                """
                UPDATE letter_threads
                SET status = 'blocked', closed_at = %(now)s, closed_by = %(u1)s
                WHERE status IN ('pending', 'active')
                  AND (
                      (initiator_id = %(u1)s AND author_id = %(u2)s)
                      OR (initiator_id = %(u2)s AND author_id = %(u1)s)
                  )
                """,
                {"u1": actor.user_id, "u2": counterparty_id, "now": now},
            )
            cur.execute(
                """
                UPDATE blind_door_sessions
                SET status = 'blocked', updated_at = %(now)s
                WHERE status IN ('waiting_match', 'active', 'completed')
                  AND (
                      (user_a = %(u1)s AND user_b = %(u2)s)
                      OR (user_a = %(u2)s AND user_b = %(u1)s)
                  )
                """,
                {"u1": actor.user_id, "u2": counterparty_id, "now": now},
            )
        conn.commit()
    return Response(status_code=204)

