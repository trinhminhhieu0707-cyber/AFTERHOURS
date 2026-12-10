"""Tests for OpenAPI schema completeness (/openapi.json, /docs) and CORS policy."""
from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import create_app


def test_openapi_schema_and_swagger_ui_complete(client):
    docs_resp = client.get("/docs")
    assert docs_resp.status_code == 200

    spec_resp = client.get("/openapi.json")
    assert spec_resp.status_code == 200
    spec = spec_resp.json()

    paths = spec["paths"]
    expected_paths = {
        "/api/v1/auth/register",
        "/api/v1/auth/login",
        "/api/v1/auth/logout",
        "/api/v1/auth/me",
        "/api/v1/auth/verify-email",
        "/api/v1/auth/resend-verification",
        "/api/v1/auth/forgot-password",
        "/api/v1/auth/reset-password",
        "/api/v1/auth/sessions",
        "/api/v1/auth/sessions/{session_id}",
        "/api/v1/auth/mfa/setup",
        "/api/v1/auth/mfa/confirm",
        "/api/v1/auth/mfa/verify",
        "/api/v1/auth/mfa/disable",
        "/api/v1/profiles/me",
        "/api/v1/topics",
        "/api/v1/support-resources",
        "/api/v1/posts",
        "/api/v1/posts/mine",
        "/api/v1/posts/{post_id}",
        "/api/v1/posts/{post_id}/block-author",
        "/api/v1/posts/{post_id}/similar",
        "/api/v1/posts/{post_id}/resonance",
        "/api/v1/posts/{post_id}/threads",
        "/api/v1/impressions/{impression_id}/feedback",
        "/api/v1/threads",
        "/api/v1/threads/{thread_id}",
        "/api/v1/threads/{thread_id}/accept",
        "/api/v1/threads/{thread_id}/decline",
        "/api/v1/threads/{thread_id}/messages",
        "/api/v1/threads/{thread_id}/messages/{message_id}/read",
        "/api/v1/threads/{thread_id}/close",
        "/api/v1/threads/{thread_id}/block",
        "/api/v1/reports",
        "/api/v1/reports/mine",
        "/api/v1/moderation/cases",
        "/api/v1/moderation/cases/{case_id}",
        "/api/v1/moderation/cases/{case_id}/claim",
        "/api/v1/moderation/cases/{case_id}/resolve",
        "/api/v1/moderation/cases/{case_id}/escalate",
        "/api/v1/admin/users",
        "/api/v1/admin/users/{user_id}",
        "/api/v1/admin/users/{user_id}/suspend",
        "/api/v1/admin/users/{user_id}/unsuspend",
        "/api/v1/admin/users/{user_id}/ban",
        "/api/v1/admin/users/{user_id}/role",
        "/api/v1/admin/audit-logs",
        "/api/v1/admin/metrics",
    }
    assert expected_paths.issubset(set(paths.keys()))

    # Explicitly absent endpoints per spec.
    assert "/api/v1/profiles/{id}" not in paths
    assert not any(p.startswith("/api/v1/ai") for p in paths)

    # Named response and error models exist for future frontend TypeScript generation.
    schemas = spec["components"]["schemas"]
    expected_schemas = {
        "ErrorCode",
        "ErrorDetail",
        "ErrorResponse",
        "AuthUserResponse",
        "MeResponse",
        "SessionListResponse",
        "ProfileResponse",
        "TopicListResponse",
        "SupportResourcesResponse",
        "PostOwnerResponse",
        "PostPublicResponse",
        "PostMineListResponse",
        "SimilarStoriesResponse",
        "SimilarStoryItem",
        "ResonanceCreatedResponse",
        "ThreadCreatedResponse",
        "ThreadListResponse",
        "ThreadDetailResponse",
        "LetterMessageCreatedResponse",
        "ThreadStatusResponse",
        "ReportCreatedResponse",
        "ReportMineListResponse",
        "MfaSetupResponse",
        "MfaVerifyResponse",
        "ModerationCaseListResponse",
        "ModerationCaseDetailResponse",
        "AdminUserListResponse",
        "AdminUserDetailResponse",
        "AuditLogListResponse",
        "AdminMetricsResponse",
    }
    assert expected_schemas.issubset(set(schemas.keys()))
    assert len(schemas["ErrorCode"]["enum"]) == 30
    me_props = schemas["MeResponse"]["properties"]
    assert "mfa_enabled" in me_props and "mfa_verified" in me_props

    # Security schemes documented.
    sec = spec["components"]["securitySchemes"]
    assert "SessionCookie" in sec
    assert "CsrfToken" in sec


def test_cors_blocks_non_localhost_by_default_and_respects_env(make_settings):
    default_app = create_app(make_settings())
    with TestClient(default_app) as tc:
        ok = tc.options(
            "/api/v1/support-resources",
            headers={
                "Origin": "http://localhost:3000",
                "Access-Control-Request-Method": "GET",
            },
        )
        assert ok.status_code == 200
        assert ok.headers.get("access-control-allow-origin") == "http://localhost:3000"

        blocked = tc.options(
            "/api/v1/support-resources",
            headers={
                "Origin": "https://evil.example.com",
                "Access-Control-Request-Method": "GET",
            },
        )
        assert "access-control-allow-origin" not in blocked.headers

    custom_app = create_app(
        make_settings(CORS_ALLOWED_ORIGINS="https://app.afterhours.example")
    )
    with TestClient(custom_app) as tc:
        allowed = tc.options(
            "/api/v1/support-resources",
            headers={
                "Origin": "https://app.afterhours.example",
                "Access-Control-Request-Method": "GET",
            },
        )
        assert allowed.status_code == 200
        assert allowed.headers.get("access-control-allow-origin") == "https://app.afterhours.example"

        not_allowed = tc.options(
            "/api/v1/support-resources",
            headers={
                "Origin": "http://localhost:3000",
                "Access-Control-Request-Method": "GET",
            },
        )
        assert "access-control-allow-origin" not in not_allowed.headers

