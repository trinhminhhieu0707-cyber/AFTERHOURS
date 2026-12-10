"""Test cho Parallel Stories. Chạy: pytest -q (không cần mạng, không cần model thật)."""
import json
import math
from pathlib import Path

from app.ai.similarity.embedding_providers import HashingProvider, TfidfProvider, lexical_tokens, prepare_text, strip_diacritics
from app.ai.similarity.eval_similarity import (ceiling_p, embed_corpus, evaluate_config, load_corpus, pick_threshold,
                             similarity_matrix, threshold_sweep)
from app.ai.similarity.similar_stories import Candidate, check_dim, dot, mmr_select, to_pgvector

HERE = Path(__file__).parent


def norm(v):
    return math.sqrt(sum(x * x for x in v))


# ---------- text & providers ----------
def test_strip_diacritics_and_tokens():
    assert strip_diacritics("Đường đi Hà Nội") == "duong di ha noi"
    assert "xin_loi" in lexical_tokens("Con xin lỗi mẹ")
    assert lexical_tokens("minh khong ngu duoc") == lexical_tokens("mình không ngủ được")  # gõ không dấu vẫn khớp


def test_prepare_text_normalizes_and_truncates():
    assert prepare_text("  a \n\n  b\t c ") == "a b c"
    assert len(prepare_text("x" * 5000, max_chars=2000)) == 2000


def test_hashing_provider_is_unit_norm_and_deterministic():
    p = HashingProvider(dim=64)
    a = p.embed(["mình nhớ mẹ nhiều lắm"])[0]
    b = p.embed(["mình nhớ mẹ nhiều lắm"])[0]
    assert a == b and len(a) == 64 and abs(norm(a) - 1) < 1e-9


def test_tfidf_requires_fit_and_ranks_similar_text_higher():
    texts = ["mình nhớ mẹ và quê nhà", "mình nhớ mẹ rất nhiều", "kỳ thi hôm nay rất khó"]
    p = TfidfProvider()
    try:
        p.embed(texts)
        raise AssertionError("phải báo lỗi khi chưa fit")
    except RuntimeError:
        pass
    v = p.fit(texts).embed(texts)
    assert abs(norm(v[0]) - 1) < 1e-9
    assert dot(v[0], v[1]) > dot(v[0], v[2])


# ---------- pgvector helpers ----------
def test_to_pgvector_format():
    assert to_pgvector([0.5, -1, 0.25]) == "[0.5,-1,0.25]"


def test_check_dim_raises_with_clear_message():
    check_dim([0.0] * 4, expected=4)
    try:
        check_dim([0.0] * 3, expected=4)
    except ValueError as e:
        assert "migration" in str(e)
        return
    raise AssertionError("sai số chiều phải báo lỗi")


# ---------- MMR & ngưỡng ----------
def test_mmr_applies_threshold_and_k_and_does_not_force_results():
    cands = [Candidate("a", 0.9, [1, 0]), Candidate("b", 0.5, [0, 1]), Candidate("c", 0.2, [0, 1])]
    assert [c.post_id for c in mmr_select(cands, k=2, threshold=0.4)] == ["a", "b"]
    assert mmr_select(cands, k=3, threshold=0.95) == []      # không đủ giống thì trả rỗng
    assert mmr_select([], k=3) == []
    assert mmr_select(cands, k=0) == []


def test_mmr_prefers_diverse_second_pick():
    a = Candidate("a", 0.90, [1.0, 0.0])
    dup = Candidate("dup", 0.88, [1.0, 0.0])    # trùng gần như hoàn toàn với a
    other = Candidate("other", 0.80, [0.0, 1.0])
    assert [c.post_id for c in mmr_select([a, dup, other], k=2, lam=1.0)] == ["a", "dup"]
    assert [c.post_id for c in mmr_select([a, dup, other], k=2, lam=0.5)] == ["a", "other"]


def test_mmr_without_vectors_falls_back_to_score_order():
    cands = [Candidate("x", 0.3), Candidate("y", 0.9), Candidate("z", 0.6)]
    assert [c.post_id for c in mmr_select(cands, k=3)] == ["y", "z", "x"]


# ---------- chỉ số đánh giá ----------
def tiny_docs():
    return [
        {"id": "1", "situation": "s1", "topic": "t1", "text": "a"},
        {"id": "2", "situation": "s1", "topic": "t1", "text": "b"},
        {"id": "3", "situation": "s2", "topic": "t1", "text": "c"},   # cùng topic khác situation: hard negative
        {"id": "4", "situation": "s2", "topic": "t1", "text": "d"},
    ]


def test_evaluate_perfect_and_worst_embeddings():
    docs = tiny_docs()
    perfect = [[1.0, 0.0], [1.0, 0.0], [0.0, 1.0], [0.0, 1.0]]
    m = evaluate_config(docs, perfect, similarity_matrix(perfect), k=1)
    assert m["p_strict"] == 1.0 and m["mrr"] == 1.0 and m["hard_negative_rate"] == 0.0
    swapped = [[1.0, 0.0], [0.0, 1.0], [1.0, 0.0], [0.0, 1.0]]       # mỗi bài gần nhất với bài khác situation
    w = evaluate_config(docs, swapped, similarity_matrix(swapped), k=1)
    assert w["p_strict"] == 0.0 and w["hard_negative_rate"] == 1.0


def test_ceiling_and_coverage_with_threshold():
    docs = tiny_docs()
    assert ceiling_p(docs, k=3) == (4 * 1) / (4 * 3)        # mỗi bài chỉ có 1 đáp án đúng
    vecs = [[1.0, 0.0], [1.0, 0.0], [0.0, 1.0], [0.0, 1.0]]
    sim = similarity_matrix(vecs)
    m = evaluate_config(docs, vecs, sim, k=3, threshold=0.99)
    assert m["coverage"] == 1.0 and m["p_returned"] == 1.0   # chỉ giữ cặp giống tuyệt đối
    assert evaluate_config(docs, vecs, sim, k=3, threshold=1.5)["coverage"] == 0.0


def test_pick_threshold_logic():
    rows = [
        {"threshold": 0.1, "p_returned": 0.5, "coverage": 1.0},
        {"threshold": 0.2, "p_returned": 0.85, "coverage": 0.6},
        {"threshold": 0.3, "p_returned": 1.0, "coverage": 0.2},
    ]
    assert pick_threshold(rows, 0.8, 0.5)["threshold"] == 0.2
    assert pick_threshold(rows, 0.99, 0.5) is None           # chỉ ngưỡng 0.3 đạt độ chính xác nhưng độ phủ thấp


# ---------- corpus seed ----------
def test_seed_corpus_wellformed_and_baseline_beats_random():
    docs = load_corpus(HERE / "similarity_corpus_seed.jsonl")
    assert len({d["id"] for d in docs}) == len(docs)
    sizes = {}
    topic_of = {}
    for d in docs:
        sizes[d["situation"]] = sizes.get(d["situation"], 0) + 1
        assert topic_of.setdefault(d["situation"], d["topic"]) == d["topic"]   # mỗi situation thuộc đúng một topic
    assert all(c >= 4 for c in sizes.values())                                  # đủ 3 đáp án đúng cho P@3
    assert any(list(topic_of.values()).count(t) >= 2 for t in set(topic_of.values()))  # có hard negative

    vecs = embed_corpus(TfidfProvider(), [d["text"] for d in docs])
    m = evaluate_config(docs, vecs, similarity_matrix(vecs), k=3)
    random_p = sum(c * (c - 1) for c in sizes.values()) / (len(docs) * (len(docs) - 1))
    assert m["p_strict"] > 2 * random_p                                         # baseline từ khóa phải hơn bừa rõ rệt
    sweep = threshold_sweep(docs, vecs, similarity_matrix(vecs), k=3)
    covs = [r["coverage"] for r in sweep]
    assert covs == sorted(covs, reverse=True)                                   # ngưỡng cao hơn thì độ phủ không tăng
