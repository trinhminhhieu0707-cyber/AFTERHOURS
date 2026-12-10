"""Rituals endpoints: Nightly Prompt, Daily Bottle, and Time Capsules.

1. `GET /api/v1/prompts/tonight`: deterministic Vietnamese nightly prompt.
2. `GET /api/v1/bottles/today` & `POST /api/v1/bottles/pick`: pick up to 1 unseen
   published post per day (grants Rule 3 read/resonance/thread access via `daily_bottles`).
3. `POST /api/v1/capsules`, `GET /api/v1/capsules`, `GET /api/v1/capsules/{id}`,
   `DELETE /api/v1/capsules/{id}`: private sealed letters to future self (7/30/90+ days).
"""
from __future__ import annotations

from datetime import timedelta
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.responses import JSONResponse

from app.config import Settings
from app.core.dependencies import (
    get_app_settings,
    get_db,
    get_policy,
    get_rate_limiter,
    require_active_member,
    require_active_member_write,
    require_verified_member_write,
)
from app.core.errors import AppError, error_responses
from app.core.idempotency import lookup_idempotency, normalize_idempotency_key, save_idempotency
from app.core.night_post_office import resolve_unsent_recipient_label
from app.core.nightly_prompts import get_nightly_prompt, night_cycle_date, resolve_prompt_question
from app.core.policy import Actor, PolicyService
from app.core.rate_limit import RATE_LIMIT_CAPSULE_CREATE, RateLimiter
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
from app.schemas.ritual import (
    CreateTimeCapsuleRequest,
    DailyBottleResponse,
    NightlyPromptResponse,
    PickDailyBottleRequest,
    TimeCapsuleDetailResponse,
    TimeCapsuleListResponse,
    TimeCapsuleSummary,
)

router = APIRouter(tags=["rituals"])


def _hydrate_public_post(cur, *, post_id: UUID, actor_id: UUID) -> PostPublicResponse | None:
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
          AND NOT EXISTS (
              SELECT 1 FROM posts p
              JOIN blocked_pairs b ON b.user_a = %(actor_id)s AND b.user_b = p.user_id
              WHERE p.id = vp.id
          )
        """,
        {"post_id": post_id, "actor_id": actor_id},
    )
    row = cur.fetchone()
    if row is None:
        return None
    topic = (
        PostTopicSummary(id=row["topic_id"], slug=row["topic_slug"], name=row["topic_name"])
        if row["topic_id"] is not None
        else None
    )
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
        topic=topic,
        published_at=row["published_at"],
        author=author,
        resonated_by_me=my_kind is not None,
        my_resonance_kind=my_kind,
        prompt_question=resolve_prompt_question(row["prompt_key"]),
        unsent_recipient=unsent_tag,
        unsent_recipient_label=resolve_unsent_recipient_label(row.get("unsent_recipient")),
        allow_proxy_reply=bool(row.get("allow_proxy_reply")),
    )


@router.get(
    "/prompts/tonight",
    status_code=200,
    response_model=NightlyPromptResponse,
    summary="Get tonight's curated Vietnamese reflection prompt",
    responses=error_responses(401, 403, 429),
)
def get_tonight_prompt(
    request: Request,
    _actor: Annotated[Actor, Depends(require_active_member)],
    db: Annotated[Database, Depends(get_db)],
) -> NightlyPromptResponse:
    now = request.app.state.clock.now()
    cycle_date, prompt = get_nightly_prompt(now)
    topic_id: int | None = None
    topic_name: str | None = None

    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id, name FROM topics WHERE slug = %(slug)s", {"slug": prompt.topic_slug})
            t_row = cur.fetchone()
            if t_row is not None:
                topic_id = int(t_row["id"])
                topic_name = t_row["name"]

    return NightlyPromptResponse(
        night_date=cycle_date,
        prompt_key=prompt.key,
        question=prompt.question,
        hint=prompt.hint,
        suggested_topic_id=topic_id,
        suggested_topic_name=topic_name,
    )


@router.get(
    "/bottles/today",
    status_code=200,
    response_model=DailyBottleResponse,
    summary="Check whether the caller has already picked tonight's message-in-a-bottle",
    responses=error_responses(401, 403, 429),
)
def get_today_bottle(
    request: Request,
    actor: Annotated[Actor, Depends(require_active_member)],
    db: Annotated[Database, Depends(get_db)],
) -> DailyBottleResponse:
    now = request.app.state.clock.now()
    today = night_cycle_date(now)

    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT post_id FROM daily_bottles
                WHERE user_id = %(uid)s AND picked_on = %(today)s
                """,
                {"uid": actor.user_id, "today": today},
            )
            row = cur.fetchone()
            if row is None:
                return DailyBottleResponse(
                    night_date=today,
                    picked_today=False,
                    already_picked_today=False,
                    post=None,
                )
            post_dto = _hydrate_public_post(cur, post_id=row["post_id"], actor_id=actor.user_id)
            return DailyBottleResponse(
                night_date=today,
                picked_today=True,
                already_picked_today=True,
                post=post_dto,
            )


@router.post(
    "/bottles/pick",
    status_code=200,
    response_model=DailyBottleResponse,
    summary="Pick up to 1 unseen message-in-a-bottle story for tonight (grants Rule 3 access)",
    responses=error_responses(400, 401, 403, 429),
)
def pick_daily_bottle(
    request: Request,
    actor: Annotated[Actor, Depends(require_verified_member_write)],
    db: Annotated[Database, Depends(get_db)],
    body: PickDailyBottleRequest | None = None,
) -> DailyBottleResponse:
    now = request.app.state.clock.now()
    today = night_cycle_date(now)
    topic_id = body.topic_id if body is not None else None

    with db.connection() as conn:
        with conn.cursor() as cur:
            # Lock user row to serialize concurrent bottle picks by the same user.
            cur.execute("SELECT id FROM users WHERE id = %(uid)s FOR UPDATE", {"uid": actor.user_id})
            cur.execute(
                """
                SELECT post_id FROM daily_bottles
                WHERE user_id = %(uid)s AND picked_on = %(today)s
                """,
                {"uid": actor.user_id, "today": today},
            )
            existing = cur.fetchone()
            if existing is not None:
                post_dto = _hydrate_public_post(cur, post_id=existing["post_id"], actor_id=actor.user_id)
                return DailyBottleResponse(
                    night_date=today,
                    picked_today=True,
                    already_picked_today=True,
                    post=post_dto,
                )

            if topic_id is not None:
                cur.execute("SELECT 1 FROM topics WHERE id = %(tid)s", {"tid": topic_id})
                if cur.fetchone() is None:
                    raise AppError(400, ErrorCode.VALIDATION_ERROR, "Invalid topic_id.")

            topic_clause = "AND p.topic_id = %(topic_id)s" if topic_id is not None else ""
            cur.execute(
                f"""
                SELECT p.id
                FROM posts p
                JOIN users u ON u.id = p.user_id AND u.status = 'active'
                WHERE p.status = 'published'
                  AND p.is_door_anchor = false
                  AND p.user_id <> %(uid)s
                  {topic_clause}
                  AND NOT EXISTS (
                      SELECT 1 FROM blocked_pairs b
                      WHERE b.user_a = %(uid)s AND b.user_b = p.user_id
                  )
                  AND NOT EXISTS (
                      SELECT 1 FROM daily_bottles db
                      WHERE db.user_id = %(uid)s AND db.post_id = p.id
                  )
                  AND NOT EXISTS (
                      SELECT 1 FROM similar_impressions si
                      WHERE si.user_id = %(uid)s AND si.recommended_post_id = p.id
                  )
                  AND NOT EXISTS (
                      SELECT 1 FROM letter_threads lt
                      WHERE lt.post_id = p.id AND (lt.initiator_id = %(uid)s OR lt.author_id = %(uid)s)
                  )
                ORDER BY random()
                LIMIT 1
                """,
                {"uid": actor.user_id, "topic_id": topic_id},
            )
            cand = cur.fetchone()
            if cand is None:
                return DailyBottleResponse(
                    night_date=today,
                    picked_today=False,
                    already_picked_today=False,
                    post=None,
                )

            picked_post_id = cand["id"]
            cur.execute(
                """
                INSERT INTO daily_bottles (user_id, post_id, picked_on, created_at)
                VALUES (%(uid)s, %(pid)s, %(today)s, %(now)s)
                """,
                {"uid": actor.user_id, "pid": picked_post_id, "today": today, "now": now},
            )
            post_dto = _hydrate_public_post(cur, post_id=picked_post_id, actor_id=actor.user_id)
        conn.commit()

    return DailyBottleResponse(
        night_date=today,
        picked_today=True,
        already_picked_today=False,
        post=post_dto,
    )


def _capsule_summary(row: dict, now) -> TimeCapsuleSummary:
    return TimeCapsuleSummary(
        id=row["id"],
        title=row["title"],
        delay_days=int(row["delay_days"]),
        created_at=row["created_at"],
        deliver_at=row["deliver_at"],
        is_unlocked=row["deliver_at"] <= now,
        opened_at=row["opened_at"],
    )


@router.post(
    "/capsules",
    status_code=201,
    response_model=TimeCapsuleSummary,
    summary="Seal a private time-capsule letter to your future self",
    responses=error_responses(400, 401, 403, 429),
)
def create_time_capsule(
    body: CreateTimeCapsuleRequest,
    request: Request,
    actor: Annotated[Actor, Depends(require_verified_member_write)],
    db: Annotated[Database, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    rate_limiter: Annotated[RateLimiter, Depends(get_rate_limiter)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> TimeCapsuleSummary | JSONResponse:
    idem_key = normalize_idempotency_key(idempotency_key)
    endpoint_key = "POST /api/v1/capsules"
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

    rate_limiter.check(f"capsule_create:{actor.user_id}", *RATE_LIMIT_CAPSULE_CREATE)
    now = request.app.state.clock.now()
    deliver_at = now + timedelta(days=body.delay_days)

    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO time_capsules (user_id, title, content, delay_days, deliver_at, created_at)
                VALUES (%(uid)s, %(title)s, %(content)s, %(days)s, %(deliver_at)s, %(now)s)
                RETURNING id, title, delay_days, created_at, deliver_at, opened_at
                """,
                {
                    "uid": actor.user_id,
                    "title": body.title,
                    "content": body.content,
                    "days": body.delay_days,
                    "deliver_at": deliver_at,
                    "now": now,
                },
            )
            row = cur.fetchone()
            summary = _capsule_summary(row, now)
            if idem_key is not None:
                save_idempotency(
                    cur,
                    user_id=actor.user_id,
                    endpoint=endpoint_key,
                    key=idem_key,
                    status_code=201,
                    body=summary.model_dump(mode="json"),
                )
        conn.commit()
    return summary


@router.get(
    "/capsules",
    status_code=200,
    response_model=TimeCapsuleListResponse,
    summary="List caller's time capsules (content stays hidden until deliver_at)",
    responses=error_responses(401, 403, 429),
)
def list_time_capsules(
    request: Request,
    actor: Annotated[Actor, Depends(require_active_member)],
    db: Annotated[Database, Depends(get_db)],
) -> TimeCapsuleListResponse:
    now = request.app.state.clock.now()
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, title, delay_days, created_at, deliver_at, opened_at
                FROM time_capsules
                WHERE user_id = %(uid)s
                ORDER BY deliver_at ASC, created_at DESC
                """,
                {"uid": actor.user_id},
            )
            rows = cur.fetchall()

    items = [_capsule_summary(r, now) for r in rows]
    ready_count = sum(1 for item in items if item.is_unlocked and item.opened_at is None)
    return TimeCapsuleListResponse(ready_count=ready_count, items=items)


@router.get(
    "/capsules/{capsule_id}",
    status_code=200,
    response_model=TimeCapsuleDetailResponse,
    summary="Open a time capsule (content is revealed only once deliver_at <= now)",
    responses=error_responses(401, 403, 404, 429),
)
def get_time_capsule(
    capsule_id: UUID,
    request: Request,
    actor: Annotated[Actor, Depends(require_active_member)],
    policy: Annotated[PolicyService, Depends(get_policy)],
    db: Annotated[Database, Depends(get_db)],
) -> TimeCapsuleDetailResponse:
    now = request.app.state.clock.now()
    with db.connection() as conn:
        with conn.cursor() as cur:
            row = policy.authorize_capsule_owner(cur, actor, capsule_id)
            unlocked = row["deliver_at"] <= now
            opened_at = row["opened_at"]
            if unlocked and opened_at is None:
                cur.execute(
                    """
                    UPDATE time_capsules
                    SET opened_at = %(now)s
                    WHERE id = %(cid)s
                    RETURNING opened_at
                    """,
                    {"now": now, "cid": capsule_id},
                )
                opened_at = cur.fetchone()["opened_at"]
        conn.commit()

    return TimeCapsuleDetailResponse(
        id=row["id"],
        title=row["title"],
        delay_days=int(row["delay_days"]),
        created_at=row["created_at"],
        deliver_at=row["deliver_at"],
        is_unlocked=unlocked,
        opened_at=opened_at,
        content=row["content"] if unlocked else None,
    )


@router.delete(
    "/capsules/{capsule_id}",
    status_code=204,
    summary="Delete a time capsule owned by the caller",
    responses=error_responses(401, 403, 404, 429),
)
def delete_time_capsule(
    capsule_id: UUID,
    actor: Annotated[Actor, Depends(require_active_member_write)],
    policy: Annotated[PolicyService, Depends(get_policy)],
    db: Annotated[Database, Depends(get_db)],
) -> Response:
    with db.connection() as conn:
        with conn.cursor() as cur:
            policy.authorize_capsule_owner(cur, actor, capsule_id)
            cur.execute("DELETE FROM time_capsules WHERE id = %(cid)s", {"cid": capsule_id})
        conn.commit()
    return Response(status_code=204)

