"""Profile, topic, and crisis support resource schemas (docs/api_spec.md section 5)."""
from __future__ import annotations

from pydantic import BaseModel, Field, field_validator


class ProfileResponse(BaseModel):
    nickname: str
    avatar_url: str | None = None
    bio: str | None = None


class UpdateProfileRequest(BaseModel):
    nickname: str | None = Field(default=None, min_length=3, max_length=30)
    avatar_url: str | None = Field(default=None, max_length=500)
    bio: str | None = Field(default=None, max_length=300)

    @field_validator("nickname")
    @classmethod
    def _clean_nickname(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cleaned = v.strip()
        if len(cleaned) < 3 or len(cleaned) > 30:
            raise ValueError("nickname must be between 3 and 30 characters")
        if any(ord(ch) < 32 for ch in cleaned):
            raise ValueError("nickname contains invalid control characters")
        return cleaned

    @field_validator("avatar_url")
    @classmethod
    def _validate_avatar_url(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cleaned = v.strip()
        if not cleaned:
            return None
        if not (cleaned.startswith("https://") or cleaned.startswith("http://")):
            raise ValueError("avatar_url must start with http:// or https://")
        return cleaned


class TopicItem(BaseModel):
    id: int
    slug: str
    name: str


class TopicListResponse(BaseModel):
    items: list[TopicItem]


class SupportResourceItem(BaseModel):
    name: str
    description: str
    contact: str
    hours: str | None = None


class SupportResourcesResponse(BaseModel):
    message: str
    items: list[SupportResourceItem]

