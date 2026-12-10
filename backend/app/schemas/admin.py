"""Admin schemas (docs/api_spec.md section 'Quản trị (/admin)')."""
from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field

from app.schemas.auth import UserRole, UserStatus
from app.schemas.moderation import SanctionType


class AdminUserItem(BaseModel):
    id: UUID
    email: str
    nickname: str
    role: UserRole
    status: UserStatus
    email_verified: bool
    mfa_enabled: bool
    created_at: datetime
    deleted_at: datetime | None = None


class AdminUserListResponse(BaseModel):
    items: list[AdminUserItem]
    next_cursor: str | None = None


class UserSanctionItem(BaseModel):
    id: UUID
    type: SanctionType
    reason: str
    case_id: UUID | None = None
    created_by: UUID
    starts_at: datetime
    ends_at: datetime | None = None


class AdminUserDetailResponse(BaseModel):
    user: AdminUserItem
    sanctions: list[UserSanctionItem]


class SuspendUserRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=500)
    ends_at: datetime


class UnsuspendUserRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=500)


class BanUserRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=500)


class ChangeUserRoleRequest(BaseModel):
    role: UserRole


class AuditLogItem(BaseModel):
    id: int
    actor_id: UUID | None = None
    action: str
    resource_type: str
    resource_id: UUID | None = None
    metadata: dict[str, Any]
    created_at: datetime


class AuditLogListResponse(BaseModel):
    items: list[AuditLogItem]
    next_cursor: str | None = None


class AdminMetricsResponse(BaseModel):
    from_ts: datetime
    to_ts: datetime
    posts_created: int
    similar_shown: int
    resonance_clicked: int
    resonance_rate: float
    letters_sent: int
    threads_started: int
    thread_continued: int
    thread_continue_rate: float
    d7_eligible_users: int
    d7_returned_users: int
    d7_return: float

