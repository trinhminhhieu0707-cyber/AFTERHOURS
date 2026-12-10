"""Profile, topic, and crisis support resource endpoints (docs/api_spec.md section 5).

Intentionally omits GET /profiles/{id}: users cannot view other users' profiles.
"""
from __future__ import annotations

from typing import Annotated

import psycopg
from fastapi import APIRouter, Depends

from app.config import Settings
from app.core.dependencies import (
    get_app_settings,
    get_db,
    require_active_member,
    require_verified_member_write,
)
from app.core.errors import AppError, error_responses
from app.core.policy import Actor
from app.core.support_resources import load_support_payload
from app.db.pool import Database
from app.schemas.common import ErrorCode
from app.schemas.profile import (
    ProfileResponse,
    SupportResourcesResponse,
    TopicItem,
    TopicListResponse,
    UpdateProfileRequest,
)

router = APIRouter(tags=["profiles"])


@router.get(
    "/profiles/me",
    status_code=200,
    response_model=ProfileResponse,
    summary="Get the current user's profile",
    responses=error_responses(401, 403, 429),
)
def get_my_profile(
    actor: Annotated[Actor, Depends(require_active_member)],
    db: Annotated[Database, Depends(get_db)],
) -> ProfileResponse:
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT nickname, avatar_url, bio
                FROM profiles
                WHERE user_id = %(user_id)s
                """,
                {"user_id": actor.user_id},
            )
            row = cur.fetchone()
    return ProfileResponse(
        nickname=row["nickname"],
        avatar_url=row["avatar_url"],
        bio=row["bio"],
    )


@router.patch(
    "/profiles/me",
    status_code=200,
    response_model=ProfileResponse,
    summary="Update the current user's profile",
    responses=error_responses(
        400,
        401,
        403,
        409,
        429,
        descriptions={
            403: "ACCOUNT_RESTRICTED, EMAIL_NOT_VERIFIED, or invalid CSRF",
            409: "NICKNAME_TAKEN",
        },
    ),
)
def update_my_profile(
    body: UpdateProfileRequest,
    actor: Annotated[Actor, Depends(require_verified_member_write)],
    db: Annotated[Database, Depends(get_db)],
) -> ProfileResponse:
    fields = body.model_fields_set
    if "nickname" in fields and body.nickname is None:
        raise AppError(400, ErrorCode.VALIDATION_ERROR, "nickname cannot be null.")

    assignments: list[str] = []
    params: dict[str, object] = {"user_id": actor.user_id}
    if "nickname" in fields:
        assignments.append("nickname = %(nickname)s")
        params["nickname"] = body.nickname
    if "avatar_url" in fields:
        assignments.append("avatar_url = %(avatar_url)s")
        params["avatar_url"] = body.avatar_url
    if "bio" in fields:
        assignments.append("bio = %(bio)s")
        params["bio"] = body.bio

    try:
        with db.connection() as conn:
            with conn.cursor() as cur:
                if assignments:
                    cur.execute(
                        f"""
                        UPDATE profiles
                        SET {', '.join(assignments)}
                        WHERE user_id = %(user_id)s
                        RETURNING nickname, avatar_url, bio
                        """,
                        params,
                    )
                else:
                    cur.execute(
                        """
                        SELECT nickname, avatar_url, bio
                        FROM profiles
                        WHERE user_id = %(user_id)s
                        """,
                        params,
                    )
                row = cur.fetchone()
            conn.commit()
    except psycopg.errors.UniqueViolation as exc:
        raise AppError(409, ErrorCode.NICKNAME_TAKEN, "This nickname is already taken.") from exc

    return ProfileResponse(
        nickname=row["nickname"],
        avatar_url=row["avatar_url"],
        bio=row["bio"],
    )


@router.get(
    "/topics",
    status_code=200,
    response_model=TopicListResponse,
    summary="List available post topics",
    responses=error_responses(401, 403, 429),
)
def list_topics(
    _actor: Annotated[Actor, Depends(require_active_member)],
    db: Annotated[Database, Depends(get_db)],
) -> TopicListResponse:
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id, slug, name FROM topics ORDER BY id ASC")
            rows = cur.fetchall()
    return TopicListResponse(
        items=[TopicItem(id=row["id"], slug=row["slug"], name=row["name"]) for row in rows]
    )


@router.get(
    "/support-resources",
    status_code=200,
    response_model=SupportResourcesResponse,
    summary="List crisis support resources from config/support_resources.json",
)
def get_support_resources(
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> SupportResourcesResponse:
    return load_support_payload(settings.resolved_support_resources_path)

