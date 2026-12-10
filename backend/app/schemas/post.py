"""Post schemas (docs/api_spec.md section 6 + Nightly Prompt & Resonance Moods)."""
from __future__ import annotations

from datetime import datetime
from enum import Enum
from uuid import UUID

from pydantic import BaseModel, Field, field_validator

from app.schemas.profile import SupportResourcesResponse


class PostType(str, Enum):
    story = "story"
    letter = "letter"


class PostStatus(str, Enum):
    pending = "pending"
    published = "published"
    in_review = "in_review"
    rejected = "rejected"
    crisis = "crisis"
    removed = "removed"


class ResonanceKind(str, Enum):
    me_too = "me_too"
    warm_hug = "warm_hug"
    thank_you = "thank_you"


class UnsentRecipientTag(str, Enum):
    ex_lover = "ex_lover"
    parents = "parents"
    past_self = "past_self"
    lost_friend = "lost_friend"
    departed = "departed"
    unspoken_sorry = "unspoken_sorry"
    unspoken_thanks = "unspoken_thanks"
    someone_far = "someone_far"


class CreatePostRequest(BaseModel):
    type: PostType
    content: str = Field(min_length=1, max_length=10000)
    topic_id: int | None = Field(default=None, ge=1)
    is_anonymous: bool = True
    prompt_key: str | None = Field(default=None, max_length=64)
    unsent_recipient: UnsentRecipientTag | None = None
    allow_proxy_reply: bool = False

    @field_validator("content")
    @classmethod
    def _non_blank_content(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("content must not be blank")
        return v


class PostTopicSummary(BaseModel):
    id: int
    slug: str
    name: str


class PostPublicAuthor(BaseModel):
    nickname: str


class PostOwnerResponse(BaseModel):
    id: UUID
    type: PostType
    content: str
    topic: PostTopicSummary | None = None
    is_anonymous: bool
    status: PostStatus
    created_at: datetime
    published_at: datetime | None = None
    support: SupportResourcesResponse | None = None
    prompt_key: str | None = None
    prompt_question: str | None = None
    unsent_recipient: UnsentRecipientTag | None = None
    unsent_recipient_label: str | None = None
    allow_proxy_reply: bool = False
    queued_for_night: bool = False
    resonance_moods_received: list[ResonanceKind] = Field(default_factory=list)


class PostPublicResponse(BaseModel):
    id: UUID
    type: PostType
    content: str
    topic: PostTopicSummary | None = None
    published_at: datetime
    author: PostPublicAuthor | None = None
    resonated_by_me: bool
    my_resonance_kind: ResonanceKind | None = None
    prompt_question: str | None = None
    unsent_recipient: UnsentRecipientTag | None = None
    unsent_recipient_label: str | None = None
    allow_proxy_reply: bool = False


PostDetailResponse = PostOwnerResponse | PostPublicResponse


class PostMineItem(BaseModel):
    id: UUID
    type: PostType
    status: PostStatus
    excerpt: str
    unsent_recipient_label: str | None = None
    created_at: datetime
    published_at: datetime | None = None


class PostMineListResponse(BaseModel):
    items: list[PostMineItem]
    next_cursor: str | None = None
