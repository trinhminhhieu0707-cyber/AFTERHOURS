"""Đánh giá Parallel Stories: so sánh embedding provider, đo Precision@k, hiệu chỉnh ngưỡng.

Định nghĩa «tương đồng»: bài j là đúng với bài i khi cùng `situation` (cùng hoàn cảnh/cảm xúc cốt lõi).
`topic` là nhóm thô hơn: cùng topic nhưng khác situation = hard negative (giống chủ đề, không giống hoàn cảnh).

Chạy:
  python eval_similarity.py similarity_corpus_seed.jsonl --providers tfidf,hashing
  python eval_similarity.py my_corpus.jsonl --providers tfidf,st:intfloat/multilingual-e5-base,st:BAAI/bge-m3
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

if __package__:
    from .embedding_providers import make_provider
    from .similar_stories import Candidate, mmr_select
else:
    from embedding_providers import make_provider
    from similar_stories import Candidate, mmr_select

try:
    import numpy as np
except ImportError:  # chạy được không cần numpy, chỉ chậm hơn
    np = None


def load_corpus(path: Path) -> list[dict]:
    rows = []
    for i, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if line.strip():
            row = json.loads(line)
            for key in ("id", "text", "situation", "topic"):
                if key not in row:
                    raise ValueError(f"dòng {i}: thiếu trường {key}")
            rows.append(row)
    return rows


def embed_corpus(provider, texts: list[str]) -> list[list[float]]:
    if hasattr(provider, "fit"):
        provider.fit(texts)
    return provider.embed(texts)


def similarity_matrix(vectors: list[list[float]]) -> list[list[float]]:
    if np is not None:
        m = np.array(vectors, dtype=float)
        return (m @ m.T).tolist()
    return [[sum(a * b for a, b in zip(u, v)) for v in vectors] for u in vectors]


def retrieve(i: int, sim: list[list[float]], vectors, k: int, lam: float, threshold: float,
             candidate_k: int = 15) -> list[int]:
    scored = sorted(((j, sim[i][j]) for j in range(len(sim)) if j != i), key=lambda x: -x[1])[:candidate_k]
    cands = [Candidate(str(j), float(s), vectors[j]) for j, s in scored]
    return [int(c.post_id) for c in mmr_select(cands, k=k, lam=lam, threshold=threshold)]


def ceiling_p(docs: list[dict], k: int) -> float:
    """Trần P@k nếu hệ thống hoàn hảo: mỗi bài có tối đa (số bài cùng situation - 1) đáp án đúng."""
    sizes: dict[str, int] = {}
    for d in docs:
        sizes[d["situation"]] = sizes.get(d["situation"], 0) + 1
    return sum(c * min(k, c - 1) for c in sizes.values()) / (len(docs) * k)


def evaluate_config(docs: list[dict], vectors, sim, k: int = 3, lam: float = 1.0, threshold: float = 0.0) -> dict:
    n = len(docs)
    hits = topic_hits = hardneg = returned_total = covered = 0
    rr_sum = 0.0
    per_sit: dict[str, list[int]] = {}
    for i in range(n):
        res = retrieve(i, sim, vectors, k, lam, threshold)
        returned_total += len(res)
        covered += bool(res)
        q_hits = 0
        first_rank = 0
        for rank, j in enumerate(res, 1):
            same_sit = docs[j]["situation"] == docs[i]["situation"]
            same_topic = docs[j]["topic"] == docs[i]["topic"]
            q_hits += same_sit
            topic_hits += same_topic
            hardneg += same_topic and not same_sit
            if same_sit and not first_rank:
                first_rank = rank
        hits += q_hits
        rr_sum += 1 / first_rank if first_rank else 0.0
        per_sit.setdefault(docs[i]["situation"], []).append(q_hits)
    return {
        "k": k, "lam": lam, "threshold": threshold, "n": n,
        "coverage": covered / n,
        "p_strict": hits / (n * k),
        "p_returned": hits / returned_total if returned_total else None,
        "topic_p_returned": topic_hits / returned_total if returned_total else None,
        "hard_negative_rate": hardneg / returned_total if returned_total else None,
        "mrr": rr_sum / n,
        "ceiling_p_strict": ceiling_p(docs, k),
        "per_situation": {s: sum(v) / (len(v) * k) for s, v in sorted(per_sit.items())},
    }


def threshold_sweep(docs, vectors, sim, k: int = 3, lam: float = 1.0, steps: int = 8) -> list[dict]:
    top1 = [max(sim[i][j] for j in range(len(sim)) if j != i) for i in range(len(sim))]
    lo, hi = min(top1), max(top1)
    grid = [round(lo + (hi - lo) * t / (steps - 1), 3) for t in range(steps)]
    return [evaluate_config(docs, vectors, sim, k, lam, th) for th in grid]


def pick_threshold(rows: list[dict], target_precision: float = 0.8, min_coverage: float = 0.5) -> dict | None:
    """Ngưỡng thấp nhất vẫn đạt độ chính xác mục tiêu và còn đủ độ phủ."""
    for r in sorted(rows, key=lambda r: r["threshold"]):
        if r["p_returned"] is not None and r["p_returned"] >= target_precision and r["coverage"] >= min_coverage:
            return r
    return None


def _f(x, pct=True):
    if x is None:
        return "   n/a"
    return f"{x:6.1%}" if pct else f"{x:6.3f}"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("corpus", type=Path)
    ap.add_argument("--providers", default="tfidf", help="phân tách bằng dấu phẩy: tfidf,hashing,st:<model>")
    ap.add_argument("--k", type=int, default=3)
    ap.add_argument("--lam", type=float, default=0.7, help="tham số MMR; 1.0 = không đa dạng hóa")
    ap.add_argument("--target-precision", type=float, default=0.8)
    ap.add_argument("--per-situation", action="store_true")
    ap.add_argument("--json-out", type=Path)
    args = ap.parse_args()

    docs = load_corpus(args.corpus)
    texts = [d["text"] for d in docs]
    n = len(docs)
    sit_sizes = {}
    for d in docs:
        sit_sizes[d["situation"]] = sit_sizes.get(d["situation"], 0) + 1
    random_p = sum(c * (c - 1) for c in sit_sizes.values()) / (n * (n - 1))
    print(f"Corpus: {n} bài, {len(sit_sizes)} situation | k={args.k} | MMR lam={args.lam}")
    print(f"Mức ngẫu nhiên (chọn bừa) ≈ {random_p:.1%} | trần P@{args.k} ≈ {ceiling_p(docs, args.k):.1%}\n")

    results = {}
    print(f"{'provider':44}{'dim':>6}{'P@k':>8}{'P@k+MMR':>9}{'P ret.':>8}{'topic P':>9}{'hardneg':>9}{'MRR':>7}")
    for spec in [s.strip() for s in args.providers.split(",") if s.strip()]:
        provider = make_provider(spec)
        vectors = embed_corpus(provider, texts)
        sim = similarity_matrix(vectors)
        plain = evaluate_config(docs, vectors, sim, args.k, 1.0)
        mmr = evaluate_config(docs, vectors, sim, args.k, args.lam)
        sweep = threshold_sweep(docs, vectors, sim, args.k, args.lam)
        picked = pick_threshold(sweep, args.target_precision)
        results[spec] = {"dim": provider.dim, "plain": plain, "mmr": mmr, "sweep": sweep, "picked": picked}
        print(f"{spec[:43]:44}{provider.dim:>6}{_f(plain['p_strict']):>8}{_f(mmr['p_strict']):>9}"
              f"{_f(plain['p_returned']):>8}{_f(plain['topic_p_returned']):>9}"
              f"{_f(plain['hard_negative_rate']):>9}{plain['mrr']:>7.3f}")

    for spec, r in results.items():
        print(f"\n[{spec}] quét ngưỡng (MMR lam={args.lam})")
        print(f"  {'ngưỡng':>8}{'phủ':>8}{'P ret.':>8}{'P@k':>8}{'hardneg':>9}")
        for row in r["sweep"]:
            print(f"  {row['threshold']:>8.3f}{_f(row['coverage']):>8}{_f(row['p_returned']):>8}"
                  f"{_f(row['p_strict']):>8}{_f(row['hard_negative_rate']):>9}")
        p = r["picked"]
        print("  -> ngưỡng đề xuất:", f"{p['threshold']:.3f} (P ret. {p['p_returned']:.1%}, phủ {p['coverage']:.1%})"
              if p else f"không có ngưỡng nào đạt P ≥ {args.target_precision:.0%} với độ phủ ≥ 50%")
        if args.per_situation:
            print("  Theo situation (P@k, không MMR):")
            for s, v in r["plain"]["per_situation"].items():
                print(f"    {s:22}{v:6.1%}")

    if args.json_out:
        args.json_out.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
