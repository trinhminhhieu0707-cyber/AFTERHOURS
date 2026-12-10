"""Tests for /api/v1/profiles/me, /api/v1/topics, and /api/v1/support-resources."""
from __future__ import annotations

import json
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient

from app.main import create_app
from tests.conftest import CaptureEmailSender, db_execute, register_user


def test_profile_get_patch_permissions_and_no_public_profile_endpoint(
    make_client,
    email_sender: CaptureEmailSender,
):
    c_anon = make_client()
    assert c_anon.get("/api/v1/profiles/me").status_code == 401

    c1 = make_client()
    user1, csrf1 = register_user(c1, email_sender, email="p1@example.com", nickname="nick_one", verify=False)

    # Unverified user can GET own profile, but CANNOT PATCH (M✓ required).
    g = c1.get("/api/v1/profiles/me")
    assert g.status_code == 200
    assert g.json() == {"nickname": "nick_one", "avatar_url": None, "bio": None}

    p_unverified = c1.patch(
        "/api/v1/profiles/me",
        json={"bio": "Night thoughts"},
        headers={"X-CSRF-Token": csrf1},
    )
    assert p_unverified.status_code == 403
    assert p_unverified.json()["error"]["code"] == "EMAIL_NOT_VERIFIED"

    # Verify email -> PATCH now succeeds.
    tok = email_sender.latest_verification_token("p1@example.com")
    assert c1.post("/api/v1/auth/verify-email", json={"token": tok}).status_code == 204

    p_ok = c1.patch(
        "/api/v1/profiles/me",
        json={
            "nickname": "nick_one_new",
            "avatar_url": "https://example.com/avatar.png",
            "bio": "Writing quietly at 2am.",
        },
        headers={"X-CSRF-Token": csrf1},
    )
    assert p_ok.status_code == 200
    assert p_ok.json() == {
        "nickname": "nick_one_new",
        "avatar_url": "https://example.com/avatar.png",
        "bio": "Writing quietly at 2am.",
    }

    # Invalid avatar scheme rejected.
    bad_avatar = c1.patch(
        "/api/v1/profiles/me",
        json={"avatar_url": "javascript:alert(1)"},
        headers={"X-CSRF-Token": csrf1},
    )
    assert bad_avatar.status_code == 400
    assert bad_avatar.json()["error"]["code"] == "VALIDATION_ERROR"

    # Duplicate nickname -> 409 NICKNAME_TAKEN.
    c2 = make_client()
    _, csrf2 = register_user(c2, email_sender, email="p2@example.com", nickname="nick_two", verify=True)
    dup = c2.patch(
        "/api/v1/profiles/me",
        json={"nickname": "NICK_ONE_NEW"},
        headers={"X-CSRF-Token": csrf2},
    )
    assert dup.status_code == 409
    assert dup.json()["error"]["code"] == "NICKNAME_TAKEN"

    # Confirm GET /api/v1/profiles/{id} does not exist (anonymity guarantee).
    assert c2.get(f"/api/v1/profiles/{user1['id']}").status_code == 404
    assert c2.get(f"/api/v1/profiles/{uuid4()}").status_code == 404

    # Explicitly setting nickname to null -> 400 VALIDATION_ERROR.
    r_null_nick = c1.patch("/api/v1/profiles/me", json={"nickname": None}, headers={"X-CSRF-Token": csrf1})
    assert r_null_nick.status_code == 400
    assert r_null_nick.json()["error"]["code"] == "VALIDATION_ERROR"


def test_topics_endpoint(make_client, email_sender: CaptureEmailSender, test_db_url: str):
    c_anon = make_client()
    assert c_anon.get("/api/v1/topics").status_code == 401

    c = make_client()
    user, _ = register_user(c, email_sender, email="top@example.com", nickname="topic_fan", verify=False)
    r = c.get("/api/v1/topics")
    assert r.status_code == 200
    items = r.json()["items"]
    assert len(items) == 10
    assert {"id", "slug", "name"} == set(items[0].keys())

    # Restricted account cannot read topics.
    db_execute(test_db_url, "UPDATE users SET status = 'banned' WHERE id = %(id)s", {"id": user["id"]})
    r_ban = c.get("/api/v1/topics")
    assert r_ban.status_code == 403
    assert r_ban.json()["error"]["code"] == "ACCOUNT_RESTRICTED"


def test_support_resources_reads_config_and_never_fabricates(client, make_settings, tmp_path: Path):
    from app.core.support_resources import DEFAULT_SUPPORT_MESSAGE

    # Default config/support_resources.json has warm general message (no digits/phone numbers) and empty items.
    r = client.get("/api/v1/support-resources")
    assert r.status_code == 200
    body = r.json()
    assert body["items"] == []
    assert isinstance(body["message"], str) and len(body["message"]) > 20
    assert not any(ch.isdigit() for ch in body["message"])

    # Missing file also safely returns default warm message and empty items list.
    missing_app = create_app(make_settings(SUPPORT_RESOURCES_PATH=str(tmp_path / "missing.json")))
    with TestClient(missing_app) as tc:
        r_missing = tc.get("/api/v1/support-resources")
        assert r_missing.status_code == 200
        assert r_missing.json() == {"message": DEFAULT_SUPPORT_MESSAGE, "items": []}

    # Custom configured JSON returns exact configured message and entries.
    cfg_file = tmp_path / "support.json"
    cfg_file.write_text(
        json.dumps(
            {
                "message": "Custom warm support message.",
                "items": [
                    {
                        "name": "Test Resource",
                        "description": "Placeholder test resource",
                        "contact": "test-contact",
                        "hours": "24/7",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    custom_app = create_app(make_settings(SUPPORT_RESOURCES_PATH=str(cfg_file)))
    with TestClient(custom_app) as tc:
        r_custom = tc.get("/api/v1/support-resources")
        assert r_custom.status_code == 200
        assert r_custom.json() == {
            "message": "Custom warm support message.",
            "items": [
                {
                    "name": "Test Resource",
                    "description": "Placeholder test resource",
                    "contact": "test-contact",
                    "hours": "24/7",
                }
            ],
        }

