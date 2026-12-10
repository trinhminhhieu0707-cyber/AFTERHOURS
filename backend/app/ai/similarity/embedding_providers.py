"""Các nhà cung cấp embedding cho Parallel Stories.

Mọi provider trả về vector đã chuẩn hóa L2, nên cosine = tích vô hướng.

  - TfidfProvider: baseline từ khóa (không ML), cần fit trên corpus. Dùng để so sánh.
  - HashingProvider: vector băm cố định, không cần fit. Chỉ dùng cho test/chạy offline.
  - SentenceTransformersProvider: model thật (e5, bge-m3, MiniLM...). Cần `pip install sentence-transformers`.
"""
from __future__ import annotations

import hashlib
import math
import re
import unicodedata
from collections import Counter
from typing import Protocol


class EmbeddingProvider(Protocol):
    name: str
    dim: int

    def embed(self, texts: list[str]) -> list[list[float]]: ...


def strip_diacritics(text: str) -> str:
    text = unicodedata.normalize("NFD", unicodedata.normalize("NFC", text).lower().replace("đ", "d"))
    return "".join(c for c in text if unicodedata.category(c) != "Mn")


def lexical_tokens(text: str, bigrams: bool = True) -> list[str]:
    """Âm tiết (tách theo khoảng trắng) không dấu + bigram. Không dấu để gộp cả người gõ không dấu."""
    words = re.findall(r"[a-z0-9]+", strip_diacritics(text))
    tokens = list(words)
    if bigrams:
        tokens += [f"{a}_{b}" for a, b in zip(words, words[1:])]
    return tokens


def prepare_text(content: str, max_chars: int = 2000) -> str:
    """Chuẩn hóa văn bản trước khi embed: gộp khoảng trắng, cắt độ dài (xấp xỉ giới hạn token của model)."""
    return re.sub(r"\s+", " ", content).strip()[:max_chars]


def _l2(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(x * x for x in vec))
    return [x / norm for x in vec] if norm else vec


class TfidfProvider:
    """Baseline từ khóa: TF-IDF (tf dạng sublinear) trên âm tiết + bigram."""

    def __init__(self) -> None:
        self.name = "tfidf"
        self.vocab: dict[str, int] = {}
        self.idf: list[float] = []
        self.dim = 0

    def fit(self, texts: list[str]) -> "TfidfProvider":
        docs = [set(lexical_tokens(t)) for t in texts]
        df = Counter(tok for d in docs for tok in d)
        self.vocab = {tok: i for i, tok in enumerate(sorted(df))}
        n = len(texts)
        self.idf = [math.log((1 + n) / (1 + df[tok])) + 1.0 for tok in sorted(df)]
        self.dim = len(self.vocab)
        return self

    def embed(self, texts: list[str]) -> list[list[float]]:
        if not self.vocab:
            raise RuntimeError("TfidfProvider cần fit() trước")
        out = []
        for t in texts:
            vec = [0.0] * self.dim
            for tok, c in Counter(lexical_tokens(t)).items():
                j = self.vocab.get(tok)
                if j is not None:
                    vec[j] = (1 + math.log(c)) * self.idf[j]
            out.append(_l2(vec))
        return out


class HashingProvider:
    """Embedding băm đặc trưng (feature hashing): xác định, không cần fit. KHÔNG dùng cho sản phẩm."""

    def __init__(self, dim: int = 256) -> None:
        self.name = f"hashing-{dim}"
        self.dim = dim

    def embed(self, texts: list[str]) -> list[list[float]]:
        out = []
        for t in texts:
            vec = [0.0] * self.dim
            for tok, c in Counter(lexical_tokens(t)).items():
                h = int.from_bytes(hashlib.md5(tok.encode("utf-8")).digest()[:8], "big")
                vec[h % self.dim] += (1 if (h >> 63) & 1 else -1) * (1 + math.log(c))
            out.append(_l2(vec))
        return out


class SentenceTransformersProvider:
    """Local sentence-transformers embedding provider for semantic similarity.

    Ví dụ model_name: "intfloat/multilingual-e5-base", "intfloat/multilingual-e5-large",
    "BAAI/bge-m3", "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2".
    Họ e5 cần tiền tố; với bài toán đối xứng (truyện <-> truyện) dùng "query: " cho CẢ HAI phía.
    """

    def __init__(self, model_name: str, prefix: str | None = None, batch_size: int = 16) -> None:
        from sentence_transformers import SentenceTransformer  # import muộn

        self.name = model_name
        self.prefix = prefix if prefix is not None else ("query: " if "e5" in model_name.lower() else "")
        self.batch_size = batch_size
        self._model = SentenceTransformer(model_name)
        self.dim = int(self._model.get_sentence_embedding_dimension())

    def embed(self, texts: list[str]) -> list[list[float]]:
        vecs = self._model.encode([self.prefix + prepare_text(t) for t in texts],
                                  batch_size=self.batch_size, normalize_embeddings=True,
                                  show_progress_bar=False)
        return [list(map(float, v)) for v in vecs]


def make_provider(spec: str) -> EmbeddingProvider:
    """spec: 'tfidf' | 'hashing' | 'st:<ten-model>'."""
    if spec == "tfidf":
        return TfidfProvider()
    if spec == "hashing":
        return HashingProvider()
    if spec.startswith("st:"):
        return SentenceTransformersProvider(spec[3:])
    raise ValueError(f"provider không hợp lệ: {spec}")
