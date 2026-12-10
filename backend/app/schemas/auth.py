"""Authentication and session schemas (docs/api_spec.md section 4)."""
from __future__ import annotations

from datetime import datetime
from enum import Enum
from uuid import UUID

from pydantic import BaseModel, EmailStr, Field, field_validator


class UserRole(str, Enum):
    member = "member"
    moderator = "moderator"
    admin = "admin"


class UserStatus(str, Enum):
    active = "active"
    suspended = "suspended"
    banned = "banned"
    deleted = "deleted"


class RegisterRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=10, max_length=128)
    nickname: str = Field(min_length=3, max_length=30)
    confirm_18: bool
    terms_version: str = Field(min_length=1, max_length=64)
    invite_code: str | None = Field(
        default=None,
        description="Required when INVITE_ONLY=true (format AH-XXXX-XXXX).",
    )

    @field_validator("nickname")
    @classmethod
    def _clean_nickname(cls, v: str) -> str:
        cleaned = v.strip()
        if len(cleaned) < 3 or len(cleaned) > 30:
            raise ValueError("nickname must be between 3 and 30 characters")
        if any(ord(ch) < 32 for ch in cleaned):
            raise ValueError("nickname contains invalid control characters")
        return cleaned

    @field_validator("terms_version")
    @classmethod
    def _clean_terms(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("terms_version must not be blank")
        return cleaned


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class AuthUserSummary(BaseModel):
    id: UUID
    email: str
    nickname: str
    email_verified: bool


class AuthUserResponse(BaseModel):
    user: AuthUserSummary


class MeResponse(BaseModel):
    id: UUID
    email: str
    nickname: str
    role: UserRole
    email_verified: bool
    status: UserStatus
    mfa_enabled: bool
    mfa_verified: bool


class MfaSetupRequest(BaseModel):
    password: str = Field(min_length=1, max_length=128)


class MfaSetupResponse(BaseModel):
    secret: str
    otpauth_uri: str


class MfaConfirmRequest(BaseModel):
    code: str = Field(min_length=6, max_length=12)


class MfaVerifyRequest(BaseModel):
    code: str = Field(min_length=6, max_length=12)


class MfaVerifyResponse(BaseModel):
    mfa_verified_at: datetime
    expires_at: datetime


class MfaDisableRequest(BaseModel):
    password: str = Field(min_length=1, max_length=128)
    code: str = Field(min_length=6, max_length=12)


class VerifyEmailRequest(BaseModel):
    token: str = Field(min_length=1, max_length=256)


class ForgotPasswordRequest(BaseModel):
    email: EmailStr


class ResetPasswordRequest(BaseModel):
    token: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=10, max_length=128)


class SessionItem(BaseModel):
    id: UUID
    user_agent: str | None
    created_at: datetime
    last_seen_at: datetime
    current: bool


class SessionListResponse(BaseModel):
    items: list[SessionItem]


class DeleteAccountRequest(BaseModel):
    password: str = Field(min_length=1, max_length=128)


class DemoStatusResponse(BaseModel):
    demo_mode: bool

