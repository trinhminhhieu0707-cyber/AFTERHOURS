"""Parallel Stories, resonance, and impression feedback endpoints (docs/api_spec.md 'Gợi ý tương đồng và resonance')."""
from __future__ import annotations

from typing import Annotated
from uuid import UUID

import psycopg
from fastapi import APIRouter, Depends, Request, Response

from app.core.dependencies import (
    get_db,
    get_policy,
    get_rate_limiter,
    require_active_member,
    require_active_member_write,
    require_verified_member_write,
)
from app.core.embedding_service import EmbeddingService
from app.core.errors import AppError, error_responses
from app.core.events import EVENT_RESONANCE_CLICKED, EVENT_SIMILAR_SHOWN, record_event
from app.core.nightly_prompts import resolve_prompt_question
from app.core.policy import Actor, PolicyService
from app.core.rate_limit import RATE_LIMIT_RESONANCE, RateLimiter
from app.db.pool import Database
from app.schemas.common import ErrorCode
from app.schemas.post import PostPublicAuthor, PostPublicResponse, PostTopicSummary, PostType, ResonanceKind
from app.schemas.similarity import (
    ImpressionFeedbackRequest,
    ResonanceCreatedResponse,
    ResonanceRequest,
    SimilarStatus,
    SimilarStoriesResponse,
    SimilarStoryItem,
)

router = APIRouter(tags=["similarity"])


def _get_embedding_service(request: Request) -> EmbeddingService:
    return request.app.state.embedding_service


@router.get(
    "/posts/{post_id}/similar",
    status_code=200,
    response_model=SimilarStoriesResponse,
    summary="Get up to 3 parallel stories for the caller's published post (24h cached, no raw score)",
    responses=error_responses(
        401,
        403,
        404,
        409,
        429,
        descriptions={
            404: "NOT_FOUND (missing or not owned by caller)",
            409: "POST_NOT_PUBLISHED",
        },
    ),
)
def get_similar_stories(
    post_id: UUID,
    request: Request,
    actor: Annotated[Actor, Depends(require_active_member)],
    policy: Annotated[PolicyService, Depends(get_policy)],
    db: Annotated[Database, Depends(get_db)],
) -> SimilarStoriesResponse:
    embedding_service = _get_embedding_service(request)

    with db.connection() as conn:
        with conn.cursor() as cur:
            policy.authorize_post_similar(cur, actor, post_id)

        result = embedding_service.get_similar(
            conn,
            actor_id=actor.user_id,
            source_post_id=post_id,
        )

        items: list[SimilarStoryItem] = []
        if result.items:
            post_ids = [UUID(item.post_id) for item in result.items]
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT vp.id, vp.type::text AS type, vp.content, vp.topic_id,
                           t.slug AS topic_slug, t.name AS topic_name,
                           vp.published_at, vp.author_nickname, vp.prompt_key,
                           (
                               SELECT r.kind FROM resonances r
                               WHERE r.post_id = vp.id AND r.user_id = %(actor_id)s
                               LIMIT 1
                           ) AS my_resonance_kind
                    FROM v_public_posts vp
                    LEFT JOIN topics t ON t.id = vp.topic_id
                    WHERE vp.id = ANY(%(post_ids)s)
                    """,
                    {"actor_id": actor.user_id, "post_ids": post_ids},
                )
                by_id = {row["id"]: row for row in cur.fetchall()}

            for sim_item in result.items:
                pid = UUID(sim_item.post_id)
                row = by_id.get(pid)
                if row is None:
                    continue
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
                resonated = my_kind is not None
                post_dto = PostPublicResponse(
                    id=row["id"],
                    type=PostType(row["type"]),
                    content=row["content"],
                    topic=topic,
                    published_at=row["published_at"],
                    author=author,
                    resonated_by_me=resonated,
                    my_resonance_kind=my_kind,
                    prompt_question=resolve_prompt_question(row["prompt_key"]),
                )
                items.append(
                    SimilarStoryItem(
                        impression_id=UUID(sim_item.impression_id),
                        post=post_dto,
                        resonated_by_me=resonated,
                    )
                )
        status = SimilarStatus(result.status)
        if status == SimilarStatus.ready and not items:
            status = SimilarStatus.no_match_yet
        if status == SimilarStatus.ready and items:
            with conn.cursor() as cur:
                record_event(
                    cur,
                    user_id=actor.user_id,
                    event_type=EVENT_SIMILAR_SHOWN,
                    payload={"source_post_id": str(post_id), "count": len(items)},
                    created_at=request.app.state.clock.now(),
                )
        conn.commit()

    return SimilarStoriesResponse(status=status, items=items)


@router.post(
    "/posts/{post_id}/resonance",
    status_code=201,
    response_model=ResonanceCreatedResponse,
    summary="Send 'me too' resonance to a post viewable under Rule 3",
    responses=error_responses(
        400,
        401,
        403,
        404,
        409,
        429,
        descriptions={
            403: "CANNOT_RESONATE_OWN_POST, EMAIL_NOT_VERIFIED, or ACCOUNT_RESTRICTED",
            404: "NOT_FOUND",
            409: "ALREADY_RESONATED",
            429: "RATE_LIMITED",
        },
    ),
)
def create_resonance(
    post_id: UUID,
    request: Request,
    actor: Annotated[Actor, Depends(require_verified_member_write)],
    policy: Annotated[PolicyService, Depends(get_policy)],
    db: Annotated[Database, Depends(get_db)],
    rate_limiter: Annotated[RateLimiter, Depends(get_rate_limiter)],
    body: ResonanceRequest | None = None,
) -> ResonanceCreatedResponse:
    rate_limiter.check(f"resonance:{actor.user_id}", *RATE_LIMIT_RESONANCE)
    from_post_id = body.from_post_id if body is not None else None
    kind = body.kind if body is not None else ResonanceKind.me_too

    try:
        with db.connection() as conn:
            with conn.cursor() as cur:
                policy.authorize_post_resonance_create(cur, actor, post_id, from_post_id=from_post_id)
                cur.execute(
                    """
                    INSERT INTO resonances (user_id, post_id, from_post_id, kind)
                    VALUES (%(uid)s, %(pid)s, %(from_pid)s, %(kind)s)
                    RETURNING post_id, kind, created_at
                    """,
                    {"uid": actor.user_id, "pid": post_id, "from_pid": from_post_id, "kind": kind.value},
                )
                row = cur.fetchone()
                record_event(
                    cur,
                    user_id=actor.user_id,
                    event_type=EVENT_RESONANCE_CLICKED,
                    payload={
                        "post_id": str(post_id),
                        "has_from_post": from_post_id is not None,
                        "kind": kind.value,
                    },
                    created_at=request.app.state.clock.now(),
                )
            conn.commit()
    except psycopg.errors.UniqueViolation as exc:
        raise AppError(409, ErrorCode.ALREADY_RESONATED, "You have already resonated with this post.") from exc

    return ResonanceCreatedResponse(
        post_id=row["post_id"],
        kind=ResonanceKind(row["kind"]),
        created_at=row["created_at"],
    )


@router.delete(
    "/posts/{post_id}/resonance",
    status_code=204,
    summary="Remove resonance from a post",
    responses=error_responses(401, 403, 404, 429),
)
def delete_resonance(
    post_id: UUID,
    actor: Annotated[Actor, Depends(require_verified_member_write)],
    policy: Annotated[PolicyService, Depends(get_policy)],
    db: Annotated[Database, Depends(get_db)],
) -> Response:
    with db.connection() as conn:
        with conn.cursor() as cur:
            policy.authorize_post_resonance_delete(cur, actor, post_id)
            cur.execute(
                "DELETE FROM resonances WHERE user_id = %(uid)s AND post_id = %(pid)s",
                {"uid": actor.user_id, "pid": post_id},
            )
        conn.commit()
    return Response(status_code=204)


@router.post(
    "/impressions/{impression_id}/feedback",
    status_code=204,
    summary="Submit relevance feedback on a similar-story impression",
    responses=error_responses(400, 401, 403, 404, 429),
)
def submit_impression_feedback(
    impression_id: UUID,
    body: ImpressionFeedbackRequest,
    actor: Annotated[Actor, Depends(require_active_member_write)],
    policy: Annotated[PolicyService, Depends(get_policy)],
    db: Annotated[Database, Depends(get_db)],
) -> Response:
    with db.connection() as conn:
        with conn.cursor() as cur:
            policy.authorize_impression_owner(cur, actor, impression_id)
            cur.execute(
                """
                UPDATE similar_impressions
                SET feedback = %(val)s
                WHERE id = %(iid)s AND user_id = %(uid)s
                """,
                {"val": body.value.value, "iid": impression_id, "uid": actor.user_id},
            )
        conn.commit()
    return Response(status_code=204)

