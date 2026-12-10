"""Phase 3 tests: embed_post worker, GET /posts/{id}/similar, resonance, impression feedback, seed_stories."""
from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from app.ai.similarity.embedding_providers import HashingProvider
from app.core.jobs import JOB_EMBED_POST, enqueue_job
from app.main import create_app
from app.scripts.seed_stories import seed_synthetic_stories
from tests.conftest import (
    CaptureEmailSender,
    db_execute,
    insert_post_with_status,
    register_user,
)


def _embed_via_worker(app, post_id: str | UUID) -> None:
    with app.state.db.connection() as conn:
        with conn.cursor() as cur:
            enqueue_job(
                cur,
                job_type=JOB_EMBED_POST,
                payload={"post_id": str(post_id)},
                idempotency_key=f"embed_post:{post_id}",
            )
        conn.commit()
    assert app.state.worker.run_once(job_types=(JOB_EMBED_POST,)) is True


def test_embed_post_worker_idempotent_and_only_embeds_published_posts(
    make_settings,
    email_sender: CaptureEmailSender,
    test_db_url: str,
):
    app = create_app(
        make_settings(SAFETY_DEV_STUB=True, EMBEDDING_PROVIDER="hashing", EMBEDDING_DIM=1024),
        email_sender=email_sender,
        embedding_provider=HashingProvider(dim=1024),
    )
    with TestClient(app) as tc:
        user, csrf = register_user(tc, email_sender, email="emb_u@example.com", nickname="emb_u", verify=True)

        # Published post gets embedded; second embed is idempotent.
        pub = tc.post(
            "/api/v1/posts",
            json={"type": "story", "content": "Đêm khuya mất ngủ, nhớ nhà da diết.", "is_anonymous": True},
            headers={"X-CSRF-Token": csrf},
        ).json()
        _embed_via_worker(app, pub["id"])
        assert app.state.embedding_service.embed_post(app.state.db, UUID(pub["id"])) is True

        emb_rows = db_execute(
            test_db_url,
            "SELECT post_id, model_name FROM post_embeddings WHERE post_id = %(pid)s",
            {"pid": pub["id"]},
        )
        assert len(emb_rows) == 1
        assert emb_rows[0]["model_name"] == "hashing-1024"

        # Non-published statuses MUST NEVER be embedded!
        for hidden_status in ("pending", "in_review", "crisis", "rejected", "removed"):
            pid = insert_post_with_status(
                test_db_url,
                user_id=user["id"],
                status=hidden_status,
                content=f"Hidden {hidden_status}",
            )
            assert app.state.embedding_service.embed_post(app.state.db, pid) is False
        assert len(db_execute(test_db_url, "SELECT post_id FROM post_embeddings")) == 1


def test_similar_stories_reuse_24h_no_raw_score_anonymity_blocks_and_threshold(
    make_settings,
    email_sender: CaptureEmailSender,
    test_db_url: str,
):
    app = create_app(
        make_settings(
            SAFETY_DEV_STUB=True,
            EMBEDDING_PROVIDER="hashing",
            EMBEDDING_DIM=1024,
            SIMILAR_THRESHOLD=0.0,
            SIMILAR_MAX=3,
        ),
        email_sender=email_sender,
        embedding_provider=HashingProvider(dim=1024),
    )
    with TestClient(app) as tc_a, TestClient(app) as tc_b, TestClient(app) as tc_c:
        user_a, csrf_a = register_user(tc_a, email_sender, email="sim_a@example.com", nickname="sim_nick_a", verify=True)
        user_b, csrf_b = register_user(tc_b, email_sender, email="sim_b@example.com", nickname="secret_nick_b", verify=True)
        user_c, csrf_c = register_user(tc_c, email_sender, email="sim_c@example.com", nickname="sim_nick_c", verify=True)

        p_a = tc_a.post(
            "/api/v1/posts",
            json={"type": "story", "content": "Đêm nay mình thấy cô đơn giữa thành phố xa lạ và nhớ mẹ.", "is_anonymous": True},
            headers={"X-CSRF-Token": csrf_a},
        ).json()
        p_b = tc_b.post(
            "/api/v1/posts",
            json={"type": "story", "content": "Thành phố rộng quá mà đêm nay mình cô đơn, chỉ muốn về với mẹ.", "is_anonymous": True},
            headers={"X-CSRF-Token": csrf_b},
        ).json()
        p_c = tc_c.post(
            "/api/v1/posts",
            json={"type": "letter", "content": "Mình cũng thức trắng đêm vì cô đơn ở thành phố xa nhà.", "is_anonymous": False},
            headers={"X-CSRF-Token": csrf_c},
        ).json()

        # Permission & error checks on GET /posts/{id}/similar:
        # 1. IDOR: B cannot query similar for A's post -> 404.
        assert tc_b.get(f"/api/v1/posts/{p_a['id']}/similar").status_code == 404
        # 2. Non-published own post -> 409 POST_NOT_PUBLISHED.
        pend_id = insert_post_with_status(test_db_url, user_id=user_a["id"], status="in_review", content="Reviewing")
        r_unpub = tc_a.get(f"/api/v1/posts/{pend_id}/similar")
        assert r_unpub.status_code == 409
        assert r_unpub.json()["error"]["code"] == "POST_NOT_PUBLISHED"
        # 3. Published own post without embedding -> pending_embedding.
        r_pend_emb = tc_a.get(f"/api/v1/posts/{p_a['id']}/similar")
        assert r_pend_emb.status_code == 200
        assert r_pend_emb.json() == {"status": "pending_embedding", "items": []}

        # Embed all 3 published posts via worker.
        _embed_via_worker(app, p_a["id"])
        _embed_via_worker(app, p_b["id"])
        _embed_via_worker(app, p_c["id"])

        r1 = tc_a.get(f"/api/v1/posts/{p_a['id']}/similar")
        assert r1.status_code == 200
        d1 = r1.json()
        assert d1["status"] == "ready"
        assert 1 <= len(d1["items"]) <= 3

        # Raw similarity score MUST NOT be exposed; anonymous author MUST NOT leak identity!
        for item in d1["items"]:
            assert "score" not in item
            assert "score" not in item["post"]
            assert item["post"]["id"] != p_a["id"]
            if item["post"]["id"] == p_b["id"]:
                assert item["post"]["author"] is None
                assert "secret_nick_b" not in r1.text
                assert user_b["id"] not in r1.text
                assert "sim_b@example.com" not in r1.text
            if item["post"]["id"] == p_c["id"]:
                assert item["post"]["author"] == {"nickname": "sim_nick_c"}

        # 24h cache reuse: second call returns exact same impression_ids without inserting new rows.
        impr_count_before = len(db_execute(test_db_url, "SELECT id FROM similar_impressions"))
        r2 = tc_a.get(f"/api/v1/posts/{p_a['id']}/similar")
        assert r2.status_code == 200
        assert [i["impression_id"] for i in r2.json()["items"]] == [i["impression_id"] for i in d1["items"]]
        assert len(db_execute(test_db_url, "SELECT id FROM similar_impressions")) == impr_count_before

        # Blocking B removes B's post from A's cached similar results immediately!
        assert tc_a.post(f"/api/v1/posts/{p_b['id']}/block-author", headers={"X-CSRF-Token": csrf_a}).status_code == 204
        r3 = tc_a.get(f"/api/v1/posts/{p_a['id']}/similar")
        assert r3.status_code == 200
        assert all(i["post"]["id"] != p_b["id"] for i in r3.json()["items"])

    # High threshold -> no_match_yet (does NOT force results!).
    strict_app = create_app(
        make_settings(
            SAFETY_DEV_STUB=True,
            EMBEDDING_PROVIDER="hashing",
            EMBEDDING_DIM=1024,
            SIMILAR_THRESHOLD=0.9999,
        ),
        email_sender=email_sender,
        embedding_provider=HashingProvider(dim=1024),
    )
    with TestClient(strict_app) as tc_s:
        _, csrf_s = register_user(tc_s, email_sender, email="sim_strict@example.com", nickname="sim_strict", verify=True)
        p_s = tc_s.post(
            "/api/v1/posts",
            json={"type": "story", "content": "Hoàn toàn khác biệt về vũ trụ học lượng tử.", "is_anonymous": True},
            headers={"X-CSRF-Token": csrf_s},
        ).json()
        _embed_via_worker(strict_app, p_s["id"])
        r_none = tc_s.get(f"/api/v1/posts/{p_s['id']}/similar")
        assert r_none.status_code == 200
        assert r_none.json() == {"status": "no_match_yet", "items": []}


def test_resonance_and_impression_feedback_permissions_idor_and_rate_limit(
    make_settings,
    email_sender: CaptureEmailSender,
    test_db_url: str,
):
    app = create_app(
        make_settings(SAFETY_DEV_STUB=True, EMBEDDING_PROVIDER="hashing", EMBEDDING_DIM=1024),
        email_sender=email_sender,
        embedding_provider=HashingProvider(dim=1024),
    )
    with TestClient(app) as tc_anon, TestClient(app) as tc_a, TestClient(app) as tc_b, TestClient(app) as tc_unv:
        assert tc_anon.post(f"/api/v1/posts/{uuid4()}/resonance").status_code == 401
        assert tc_anon.delete(f"/api/v1/posts/{uuid4()}/resonance").status_code == 401
        assert tc_anon.post(f"/api/v1/impressions/{uuid4()}/feedback", json={"value": "relevant"}).status_code == 401

        user_a, csrf_a = register_user(tc_a, email_sender, email="res_a@example.com", nickname="res_a", verify=True)
        user_b, csrf_b = register_user(tc_b, email_sender, email="res_b@example.com", nickname="res_b", verify=True)
        _, csrf_unv = register_user(tc_unv, email_sender, email="res_u@example.com", nickname="res_u", verify=False)

        p_a = tc_a.post(
            "/api/v1/posts",
            json={"type": "story", "content": "Mình hay thức khuya nghe mưa rơi.", "is_anonymous": True},
            headers={"X-CSRF-Token": csrf_a},
        ).json()
        p_b = tc_b.post(
            "/api/v1/posts",
            json={"type": "story", "content": "Đêm mưa rơi làm mình thao thức cả đêm.", "is_anonymous": True},
            headers={"X-CSRF-Token": csrf_b},
        ).json()
        _embed_via_worker(app, p_a["id"])
        _embed_via_worker(app, p_b["id"])

        # Unverified user -> 403 EMAIL_NOT_VERIFIED.
        assert (
            tc_unv.post(f"/api/v1/posts/{p_b['id']}/resonance", headers={"X-CSRF-Token": csrf_unv}).json()["error"]["code"]
            == "EMAIL_NOT_VERIFIED"
        )
        # Missing CSRF -> 403.
        assert tc_a.post(f"/api/v1/posts/{p_b['id']}/resonance").status_code == 403
        # Cannot resonate own post -> 403 CANNOT_RESONATE_OWN_POST.
        r_own = tc_a.post(f"/api/v1/posts/{p_a['id']}/resonance", headers={"X-CSRF-Token": csrf_a})
        assert r_own.status_code == 403
        assert r_own.json()["error"]["code"] == "CANNOT_RESONATE_OWN_POST"
        # Unseen post (before similar) -> 404 NOT_FOUND.
        assert tc_a.post(f"/api/v1/posts/{p_b['id']}/resonance", headers={"X-CSRF-Token": csrf_a}).status_code == 404

        # Fetch similar -> exposes p_b to A and returns impression_id.
        sim = tc_a.get(f"/api/v1/posts/{p_a['id']}/similar").json()
        assert sim["status"] == "ready"
        impr_id = sim["items"][0]["impression_id"]

        # Resonate with p_b -> 201; duplicate -> 409 ALREADY_RESONATED.
        r_ok = tc_a.post(
            f"/api/v1/posts/{p_b['id']}/resonance",
            json={"from_post_id": p_a["id"]},
            headers={"X-CSRF-Token": csrf_a},
        )
        assert r_ok.status_code == 201
        assert tc_a.get(f"/api/v1/posts/{p_b['id']}").json()["resonated_by_me"] is True

        r_dup = tc_a.post(f"/api/v1/posts/{p_b['id']}/resonance", headers={"X-CSRF-Token": csrf_a})
        assert r_dup.status_code == 409
        assert r_dup.json()["error"]["code"] == "ALREADY_RESONATED"

        # Delete resonance -> 204; second delete -> 404.
        assert tc_a.delete(f"/api/v1/posts/{p_b['id']}/resonance", headers={"X-CSRF-Token": csrf_a}).status_code == 204
        assert tc_a.delete(f"/api/v1/posts/{p_b['id']}/resonance", headers={"X-CSRF-Token": csrf_a}).status_code == 404

        # Rate limit 100/day/user on resonance.
        day_window = datetime.fromtimestamp(
            (int(datetime.now(timezone.utc).timestamp()) // 86400) * 86400, tz=timezone.utc
        )
        db_execute(
            test_db_url,
            "INSERT INTO rate_limits (bucket, window_start, count) VALUES (%(b)s, %(w)s, 100) ON CONFLICT (bucket, window_start) DO UPDATE SET count = 100",
            {"b": f"resonance:{user_a['id']}", "w": day_window},
        )
        r_rl = tc_a.post(f"/api/v1/posts/{p_b['id']}/resonance", headers={"X-CSRF-Token": csrf_a})
        assert r_rl.status_code == 429
        assert int(r_rl.headers["Retry-After"]) >= 1

        # Feedback: IDOR by B -> 404; invalid value -> 400; missing CSRF -> 403; owner A -> 204.
        assert tc_b.post(f"/api/v1/impressions/{impr_id}/feedback", json={"value": "relevant"}, headers={"X-CSRF-Token": csrf_b}).status_code == 404
        assert tc_a.post(f"/api/v1/impressions/{impr_id}/feedback", json={"value": "bad"}, headers={"X-CSRF-Token": csrf_a}).status_code == 400
        assert tc_a.post(f"/api/v1/impressions/{impr_id}/feedback", json={"value": "relevant"}).status_code == 403
        assert tc_a.post(f"/api/v1/impressions/{impr_id}/feedback", json={"value": "relevant"}, headers={"X-CSRF-Token": csrf_a}).status_code == 204
        fb = db_execute(test_db_url, "SELECT feedback FROM similar_impressions WHERE id = %(id)s", {"id": impr_id})[0]["feedback"]
        assert fb == "relevant"


def test_seed_stories_dev_only_and_idempotent(test_db_url: str):
    with pytest.raises(RuntimeError, match="production"):
        seed_synthetic_stories(test_db_url, app_env="production")

    s1 = seed_synthetic_stories(
        test_db_url,
        app_env="development",
        embedding_provider_spec="hashing",
        embedding_dim=1024,
    )
    assert s1["created_posts"] == 40
    assert s1["embedded_posts"] == 40
    assert len(db_execute(test_db_url, "SELECT post_id FROM post_embeddings")) == 40

    # Re-running is idempotent.
    s2 = seed_synthetic_stories(
        test_db_url,
        app_env="development",
        embedding_provider_spec="hashing",
        embedding_dim=1024,
    )
    assert s2["created_posts"] == 0
    assert s2["skipped_posts"] == 40

