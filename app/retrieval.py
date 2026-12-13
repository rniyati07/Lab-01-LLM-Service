"""Validated local vector store, BM25, RRF and asynchronous NVIDIA reranking."""
import hashlib
import json
import math
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import httpx
import numpy as np

EMBED_MODEL = "nvidia/nemotron-3.5-embed-1b"
EMBED_URL = "https://integrate.api.nvidia.com/v1/embeddings"
RERANK_MODEL = "nvidia/nemotron-3.5-rerank-1b"
RERANK_URL = f"https://ai.api.nvidia.com/v1/retrieval/{RERANK_MODEL}/reranking"
DIMENSIONS = 2048
CANDIDATES = 20
TOP_K = 5
RRF_K = 60


def tokenize(text):
    return re.findall(r"[^\W_]+", text.casefold(), flags=re.UNICODE)


def sha256(raw):
    return hashlib.sha256(raw).hexdigest()


class BM25:
    """Okapi BM25 with positive smoothed IDF, k1=1.5 and b=0.75."""
    def __init__(self, texts):
        counts = [Counter(tokenize(t)) for t in texts]
        self.counts = counts
        lengths = np.array([sum(c.values()) for c in counts], dtype=float)
        if not len(counts) or not lengths.mean():
            raise ValueError("Empty BM25 corpus")
        self.denominator = 1.5 * (0.25 + 0.75 * lengths / lengths.mean())
        df = Counter(term for c in counts for term in c)
        self.idf = {term: math.log1p((len(counts) - n + 0.5) / (n + 0.5))
                    for term, n in df.items()}

    def scores(self, query):
        scores = np.zeros(len(self.counts), dtype=float)
        for term in sorted(set(tokenize(query))):
            if term not in self.idf:
                continue
            tf = np.array([c[term] for c in self.counts], dtype=float)
            scores += self.idf[term] * 2.5 * tf / (tf + self.denominator)
        return scores


def ranked(scores, limit, positive_only=False):
    return sorted((i for i, s in enumerate(scores) if not positive_only or s > 0),
                  key=lambda i: (-float(scores[i]), i))[:limit]


def reciprocal_rank_fusion(*rankings, limit=CANDIDATES):
    scores = {}
    for ranking in rankings:
        for rank, idx in enumerate(dict.fromkeys(ranking), 1):
            scores[idx] = scores.get(idx, 0.0) + 1.0 / (RRF_K + rank)
    return sorted(scores, key=lambda i: (-scores[i], i))[:limit], scores


@dataclass(frozen=True)
class Hit:
    chunk: dict
    vector_score: float
    bm25_score: float | None = None
    rrf_score: float | None = None
    rerank_score: float | None = None


class VectorStore:
    def __init__(self, directory):
        directory = Path(directory)
        raw = (directory / "chunks.json").read_bytes()
        vector_path = directory / "vectors.npy"
        m = json.loads((directory / "manifest.json").read_text(encoding="utf-8-sig"))
        chunks = json.loads(raw.decode("utf-8-sig"))
        if not isinstance(chunks, list) or not chunks:
            raise ValueError("Empty or invalid chunk list")
        ids = []
        for c in chunks:
            if not isinstance(c, dict) or c.get("status") != "reviewed":
                raise ValueError("Invalid or unreviewed chunk")
            if any(not isinstance(c.get(k), str) or not c[k].strip()
                   for k in ("chunk_id", "source", "section", "text")):
                raise ValueError("Missing chunk metadata")
            pages = c.get("source_pages")
            if (not isinstance(pages, list) or not pages or
                    any(type(p) is not int or p < 1 for p in pages) or
                    c.get("page") not in pages):
                raise ValueError("Invalid source-page references")
            ids.append(c["chunk_id"])
        if len(set(ids)) != len(ids):
            raise ValueError("Duplicate chunk IDs")
        expected = {"schema_version": 1, "embedding_model": EMBED_MODEL,
                    "dimensions": DIMENSIONS, "input_type": "passage", "normalized": True,
                    "dtype": "float32", "chunk_count": len(chunks), "chunk_ids": ids,
                    "chunks_sha256": sha256(raw), "vectors_sha256": sha256(vector_path.read_bytes())}
        for key, value in expected.items():
            if m.get(key) != value:
                raise ValueError(f"Index manifest mismatch: {key}")
        vectors = np.load(vector_path, allow_pickle=False)
        if vectors.shape != (len(chunks), DIMENSIONS) or vectors.dtype != np.float32:
            raise ValueError("Invalid vector shape or dtype")
        if not np.isfinite(vectors).all() or not np.allclose(np.linalg.norm(vectors, axis=1), 1, atol=1e-5):
            raise ValueError("Invalid vector values or norms")
        vectors.setflags(write=False)
        self.chunks, self.vectors, self.manifest = chunks, vectors, m
        self.bm25 = BM25([c["text"] for c in chunks])

    def vector_scores(self, vector):
        q = np.asarray(vector, dtype=np.float32)
        if q.shape != (DIMENSIONS,) or not np.isfinite(q).all():
            raise ValueError("Invalid query vector")
        norm = np.linalg.norm(q.astype(np.float64))
        if not norm or not np.isfinite(norm):
            raise ValueError("Invalid query norm")
        return self.vectors @ (q / norm).astype(np.float32)

    def vector_search(self, vector, limit=TOP_K):
        scores = self.vector_scores(vector)
        return [Hit(self.chunks[i], float(scores[i])) for i in ranked(scores, limit)]

    def hybrid_search(self, question, vector, limit=CANDIDATES):
        dense = self.vector_scores(vector)
        sparse = self.bm25.scores(question)
        # Do not award RRF credit to documents with no keyword match.
        indices, fusion = reciprocal_rank_fusion(ranked(dense, limit),
                                                 ranked(sparse, limit, positive_only=True),
                                                 limit=limit)
        return [Hit(self.chunks[i], float(dense[i]), float(sparse[i]), fusion[i]) for i in indices]


async def embed_query(client, question):
    response = await client.post(EMBED_URL, json={"model": EMBED_MODEL,
        "input": [question], "input_type": "query", "encoding_format": "float",
        "dimensions": DIMENSIONS, "truncate": "NONE"})
    if not response.is_success:
        raise RuntimeError(f"NVIDIA query embedding failed: HTTP {response.status_code}")
    payload = response.json()
    rows = payload.get("data")
    if (payload.get("model") not in (None, EMBED_MODEL) or not isinstance(rows, list)
            or len(rows) != 1 or rows[0].get("index") != 0):
        raise ValueError("Unexpected query embedding response")
    vector = np.asarray(rows[0].get("embedding"), dtype=np.float32)
    if vector.shape != (DIMENSIONS,) or not np.isfinite(vector).all() or not np.any(vector):
        raise ValueError("Invalid query embedding")
    return vector


async def rerank(client, question, hits, limit=TOP_K):
    if not hits:
        return []
    response = await client.post(RERANK_URL, json={"model": RERANK_MODEL,
        "query": {"text": question}, "passages": [{"text": h.chunk["text"]} for h in hits]})
    if not response.is_success:
        raise RuntimeError(f"NVIDIA reranking failed: HTTP {response.status_code}")
    rows = response.json().get("rankings")
    if not isinstance(rows, list) or len(rows) != len(hits):
        raise ValueError("Reranking count mismatch")
    scores = {}
    for row in rows:
        i, score = row.get("index"), row.get("logit")
        if (type(i) is not int or not 0 <= i < len(hits) or i in scores or
                type(score) not in (int, float) or not math.isfinite(score)):
            raise ValueError("Invalid reranking index or score")
        scores[i] = float(score)
    indices = sorted(scores, key=lambda i: (-scores[i], i))[:limit]
    return [Hit(hits[i].chunk, hits[i].vector_score, hits[i].bm25_score,
                hits[i].rrf_score, scores[i]) for i in indices]


async def retrieve(store, client, question, mode="reranked"):
    """Standalone question in; ordered hits out. No answer generation or gate yet."""
    question = question.strip()
    if not question:
        raise ValueError("Question is empty")
    if mode not in ("vector", "hybrid", "reranked"):
        raise ValueError("Unknown retrieval mode")
    vector = await embed_query(client, question)
    if mode == "vector":
        return store.vector_search(vector)
    hits = store.hybrid_search(question, vector)
    if mode == "hybrid":
        return hits[:TOP_K]
    return await rerank(client, question, hits)
