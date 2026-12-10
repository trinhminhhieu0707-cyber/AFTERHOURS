"""Schemas for Nightly Prompts, Daily Bottle, and Time Capsules."""
from __future__ import annotations

from datetime import date, datetime
from uuid import UUID

from pydantic import BaseModel, Field, field_validator

from app.schemas.post import PostPublicResponse


class NightlyPromptResponse(BaseModel):
    night_date: date
    prompt_key: str
    question: str
    hint: str
    suggested_topic_id: int | None = None
    suggested_topic_name: str | None = None


class PickDailyBottleRequest(BaseModel):
    topic_id: int | None = Field(default=None, ge=1)


class DailyBottleResponse(BaseModel):
    night_date: date
    picked_today: bool
    already_picked_today: bool = False
    post: PostPublicResponse | None = None


class CreateTimeCapsuleRequest(BaseModel):
    title: str | None = Field(default=None, max_length=120)
    content: str = Field(min_length=1, max_length=10000)
    delay_days: int = Field(default=7, ge=1, le=365)

    @field_validator("content")
    @classmethod
    def _non_blank_content(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("content must not be blank")
        return v

    @field_validator("title")
    @classmethod
    def _clean_title(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cleaned = v.strip()
        return cleaned if cleaned else None


class TimeCapsuleSummary(BaseModel):
    id: UUID
    title: str | None = None
    delay_days: int
    created_at: datetime
    deliver_at: datetime
    is_unlocked: bool
    opened_at: datetime | None = None


class TimeCapsuleListResponse(BaseModel):
    ready_count: int
    items: list[TimeCapsuleSummary]


class TimeCapsuleDetailResponse(BaseModel):
    id: UUID
    title: str | None = None
    delay_days: int
    created_at: datetime
    deliver_at: datetime
    is_unlocked: bool
    opened_at: datetime | None = None
    content: str | None = None

