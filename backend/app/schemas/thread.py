"""Schemas for delayed letter threads and messages (docs/api_spec.md 'Thư qua lại')."""
from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator

from app.schemas.post import PostPublicResponse
from app.schemas.profile import SupportResourcesResponse


class ThreadStatus(str, Enum):
    pending = "pending"
    active = "active"
    declined = "declined"
    closed = "closed"
    blocked = "blocked"


class MessageStatus(str, Enum):
    pending = "pending"
    scheduled = "scheduled"
    in_review = "in_review"
    delivered = "delivered"
    rejected = "rejected"
    cancelled = "cancelled"


ThreadRole = Literal["author", "initiator"]
ParticipantLabel = Literal["Tác giả", "Người viết thư"]
ThreadKind = Literal["standard", "unsent_proxy", "blind_doors"]


class CreateThreadRequest(BaseModel):
    content: str = Field(min_length=1, max_length=5000)

    @field_validator("content")
    @classmethod
    def _non_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("content must not be blank")
        return v


class SendMessageRequest(BaseModel):
    content: str = Field(min_length=1, max_length=5000)

    @field_validator("content")
    @classmethod
    def _non_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("content must not be blank")
        return v


class ThreadBrief(BaseModel):
    id: UUID
    status: ThreadStatus


class LetterMessageCreatedResponse(BaseModel):
    id: UUID
    seq: int
    status: MessageStatus
    deliver_at: datetime
    support: SupportResourcesResponse | None = None


class ThreadCreatedResponse(BaseModel):
    thread: ThreadBrief
    message: LetterMessageCreatedResponse


class ThreadListItem(BaseModel):
    id: UUID
    status: ThreadStatus
    role: ThreadRole
    thread_kind: ThreadKind = "standard"
    counterparty_label: ParticipantLabel
    post_excerpt: str
    last_delivered_at: datetime | None = None
    unread_count: int


class ThreadListResponse(BaseModel):
    items: list[ThreadListItem]
    next_cursor: str | None = None


class ThreadMessageItem(BaseModel):
    """Never leaks sender_id, email, or nickname; uses generic role label only."""

    id: UUID
    seq: int
    content: str
    status: MessageStatus
    is_mine: bool
    sender_label: ParticipantLabel
    deliver_at: datetime
    delivered_at: datetime | None = None
    read_at: datetime | None = None
    created_at: datetime
    support: SupportResourcesResponse | None = None


class ThreadDetailResponse(BaseModel):
    id: UUID
    status: ThreadStatus
    role: ThreadRole
    thread_kind: ThreadKind = "standard"
    counterparty_label: ParticipantLabel
    max_letters: int
    post: PostPublicResponse
    messages: list[ThreadMessageItem]
    can_request_extend: bool = False
    extend_requested_by_me: bool = False
    extend_requested_by_counterparty: bool = False
    naturally_completed: bool = False


class ThreadStatusResponse(BaseModel):
    status: ThreadStatus


class ThreadExtendResponse(BaseModel):
    status: ThreadStatus
    max_letters: int
    extended: bool
    extend_requested_by_me: bool
    extend_requested_by_counterparty: bool

