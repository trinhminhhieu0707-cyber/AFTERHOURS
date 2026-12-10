"""Schemas for Parallel Stories (/similar), resonance moods, and impression feedback."""
from __future__ import annotations

from datetime import datetime
from enum import Enum
from uuid import UUID

from pydantic import BaseModel

from app.schemas.post import PostPublicResponse, ResonanceKind


class SimilarStatus(str, Enum):
    ready = "ready"
    no_match_yet = "no_match_yet"
    pending_embedding = "pending_embedding"


class SimilarStoryItem(BaseModel):
    """Never exposes raw cosine similarity score."""

    impression_id: UUID
    post: PostPublicResponse
    resonated_by_me: bool


class SimilarStoriesResponse(BaseModel):
    status: SimilarStatus
    items: list[SimilarStoryItem]


class ResonanceRequest(BaseModel):
    from_post_id: UUID | None = None
    kind: ResonanceKind = ResonanceKind.me_too


class ResonanceCreatedResponse(BaseModel):
    post_id: UUID
    kind: ResonanceKind = ResonanceKind.me_too
    created_at: datetime


class ImpressionFeedbackValue(str, Enum):
    relevant = "relevant"
    not_relevant = "not_relevant"


class ImpressionFeedbackRequest(BaseModel):
    value: ImpressionFeedbackValue
