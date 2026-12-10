"""Tests for /ready DB readiness probe and safe portfolio DEMO_MODE guards."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from tests.conftest import CaptureEmailSender


def test_readiness_probe_ok_and_503_when_db_unreachable(
    make_settings,
    email_sender: CaptureEmailSender,
):
    app = create_app(make_settings(), email_sender=email_sender)
    with TestClient(app) as tc:
        ok = tc.get("/ready")
        assert ok.status_code == 200
        assert ok.json() == {"status": "ready", "database": "ok"}

    # Simulate unreachable DB on readiness check -> 503 degraded.
    broken_app = create_app(make_settings(), email_sender=email_sender)
    with TestClient(broken_app) as tc:
        broken_app.state.db.close()
        bad = tc.get("/ready")
        assert bad.status_code == 503
        assert bad.json()["status"] == "degraded"


def test_demo_mode_blocked_in_production_and_works_in_non_prod(
    make_settings,
    email_sender: CaptureEmailSender,
):
    # 1. Production boot guard MUST refuse DEMO_MODE=true.
    with pytest.raises(RuntimeError, match="DEMO_MODE"):
        create_app(
            make_settings(
                app_env="production",
                SAFETY_MODE="manual_review",
                SAFETY_DEV_STUB=False,
                COOKIE_SECURE=True,
                EMAIL_PROVIDER="manual",
                MFA_ENCRYPTION_KEY="0" * 64,
                SECRET_KEY="prod-secret-key-at-least-32-bytes-long-ok",
                DEMO_MODE=True,
            ),
            email_sender=email_sender,
        )

    # 2. Default DEMO_MODE=false -> demo-status false and demo-login returns 404.
    app_off = create_app(make_settings(DEMO_MODE=False), email_sender=email_sender)
    with TestClient(app_off) as tc:
        st = tc.get("/api/v1/auth/demo-status")
        assert st.status_code == 200
        assert st.json() == {"demo_mode": False}
        assert tc.post("/api/v1/auth/demo-login").status_code == 404

    # 3. Non-prod DEMO_MODE=true -> one-click login sets cookies and seeds live demo experience.
    app_on = create_app(make_settings(DEMO_MODE=True), email_sender=email_sender)
    with TestClient(app_on) as tc:
        assert tc.get("/api/v1/auth/demo-status").json() == {"demo_mode": True}
        login = tc.post("/api/v1/auth/demo-login")
        assert login.status_code == 200, login.text
        assert login.json()["user"]["email"] == "demo@afterhours.example"
        csrf = login.headers["X-CSRF-Token"]
        assert csrf

        # Demo user immediately sees a waiting 'sleepless' door and can pick a seeded Unsent Letter.
        doors = tc.get("/api/v1/doors").json()
        assert "sleepless" in doors["waiting_moods"]
        pick = tc.post("/api/v1/unsent/pick", headers={"X-CSRF-Token": csrf}, json={})
        assert pick.status_code == 200
        assert pick.json()["status"] == "picked"

