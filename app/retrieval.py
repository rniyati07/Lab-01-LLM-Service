"""Validated local vector store, BM25, RRF and Cloudflare Workers AI inference."""
import hashlib
import json
import math
import os
import re
import unicodedata
from bisect import bisect_left, bisect_right
from collections import Counter
from dataclasses import dataclass
from itertools import accumulate
from pathlib import Path

import httpx
import numpy as np

EMBED_MODEL = "@cf/qwen/qwen3-embedding-0.6b"
EMBED_URL = f"ai/run/{EMBED_MODEL}"
RERANK_MODEL = "@cf/baai/bge-reranker-base"
RERANK_URL = f"ai/run/{RERANK_MODEL}"
DIMENSIONS = 1024
CANDIDATES = 20
TOP_K = 5
RRF_K = 60
# Leave room in Qwen's 8,192-token context for the default query instruction.
EMBED_INPUT_BYTES = 7680
# BGE accepts 512 tokens per pair. Budget conservatively in UTF-8 bytes,
# reserving space for tokenizer formatting and passage text.
RERANK_PAIR_BYTES = 504
RERANK_QUERY_BYTES = 384
RERANK_OVERLAP_BYTES = 64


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


def cloudflare_client_options():
    account_id = os.getenv("CLOUDFLARE_ACCOUNT_ID", "").strip()
    token = os.getenv("CLOUDFLARE_API_TOKEN", "").strip()
    if not account_id:
        raise ValueError("CLOUDFLARE_ACCOUNT_ID is missing")
    if not re.fullmatch(r"[A-Za-z0-9_-]+", account_id):
        raise ValueError("CLOUDFLARE_ACCOUNT_ID contains invalid characters")
    if not token:
        raise ValueError("CLOUDFLARE_API_TOKEN is missing")
    return {
        "base_url": f"https://api.cloudflare.com/client/v4/accounts/{account_id}/",
        "headers": {"Authorization": f"Bearer {token}"},
    }


def _text_byte_cost(character):
    # Unicode compatibility normalization can expand individual characters.
    return max(len(character.encode("utf-8")),
               len(unicodedata.normalize("NFKC", character).encode("utf-8")))


def embedding_payload(texts, input_type):
    if (input_type not in ("query", "passage") or not isinstance(texts, (list, tuple))
            or not 1 <= len(texts) <= 32):
        raise ValueError("Expected 1 to 32 embedding texts and a query or passage input type")
    if any(not isinstance(text, str) or not text.strip() for text in texts):
        raise ValueError("Embedding texts must be nonempty strings")
    if any(sum(map(_text_byte_cost, text)) > EMBED_INPUT_BYTES for text in texts):
        raise ValueError("Embedding input is too long for the Cloudflare model")
    field = "queries" if input_type == "query" else "documents"
    return {field: list(texts)}


def _workers_ai_result(response: httpx.Response, operation):
    if not response.is_success:
        raise RuntimeError(f"Cloudflare {operation} failed: HTTP {response.status_code}")
    try:
        payload = response.json()
    except ValueError:
        raise ValueError(f"Invalid Cloudflare {operation} response") from None
    if isinstance(payload, dict) and payload.get("success") is False:
        raise RuntimeError(f"Cloudflare {operation} failed")
    if (not isinstance(payload, dict) or payload.get("success") is not True
            or not isinstance(payload.get("result"), dict)):
        raise ValueError(f"Invalid Cloudflare {operation} response")
    return payload["result"]


def parse_embeddings(response: httpx.Response, count):
    result = _workers_ai_result(response, "embedding")
    shape, rows = result.get("shape"), result.get("data")
    if (not isinstance(shape, list) or any(type(size) is not int for size in shape)
            or shape != [count, DIMENSIONS]):
        raise ValueError("Unexpected embedding shape")
    if not isinstance(rows, list) or len(rows) != count:
        raise ValueError("Embedding count mismatch")
    for row in rows:
        if not isinstance(row, list) or len(row) != DIMENSIONS:
            raise ValueError("Unexpected embedding shape")
        if any(type(value) not in (int, float) for value in row):
            raise ValueError("Invalid embedding value")
    try:
        with np.errstate(over="ignore"):
            vectors = np.asarray(rows, dtype=np.float32)
    except (ValueError, OverflowError):
        raise ValueError("Invalid embedding value") from None
    if not np.isfinite(vectors).all():
        raise ValueError("Non-finite embedding value")
    norms = np.linalg.norm(vectors.astype(np.float64), axis=1)
    if np.any(norms <= 0):
        raise ValueError("Invalid embedding norm")
    return (vectors / norms[:, None]).astype(np.float32)


async def embed_query(client, question):
    response = await client.post(EMBED_URL, json=embedding_payload([question], "query"))
    return parse_embeddings(response, 1)[0]


class RerankingQueryTooLong(ValueError):
    pass


def _context_budget(question):
    query_bytes = sum(map(_text_byte_cost, question))
    if query_bytes > RERANK_QUERY_BYTES:
        raise RerankingQueryTooLong("The reranking query is too long. Shorten the question and try again.")
    return RERANK_PAIR_BYTES - query_bytes


def _context_windows(text, budget):
    offsets = list(accumulate(map(_text_byte_cost, text), initial=0))
    start = 0
    while start < len(text):
        end = bisect_right(offsets, offsets[start] + budget, lo=start + 1) - 1
        yield text[start:end]
        if end == len(text):
            break
        start = bisect_left(offsets, offsets[end] - RERANK_OVERLAP_BYTES, lo=start + 1)


def _parse_rerank_scores(response, count):
    rows = _workers_ai_result(response, "reranking").get("response")
    if not isinstance(rows, list) or len(rows) != count:
        raise ValueError("Reranking count mismatch")
    scores = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Invalid reranking score entry")
        index, score = row.get("id"), row.get("score")
        if (type(index) is not int or not 0 <= index < count or index in scores
                or type(score) not in (int, float)):
            raise ValueError("Invalid reranking index or score")
        try:
            score = float(score)
        except OverflowError:
            raise ValueError("Invalid reranking score") from None
        if not math.isfinite(score):
            raise ValueError("Invalid reranking score")
        scores[index] = score
    return scores


async def rerank(client, question, hits, limit=TOP_K):
    if not hits:
        return []
    budget = _context_budget(question)
    windows = [(i, window) for i, hit in enumerate(hits)
               for window in _context_windows(hit.chunk["text"], budget)]
    scores = {}
    for start in range(0, len(windows), CANDIDATES):
        batch = windows[start:start + CANDIDATES]
        response = await client.post(RERANK_URL, json={
            "query": question, "contexts": [{"text": window} for _, window in batch],
            "top_k": len(batch),
        })
        for index, score in _parse_rerank_scores(response, len(batch)).items():
            hit_index = batch[index][0]
            scores[hit_index] = max(score, scores.get(hit_index, -math.inf))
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
    if mode == "reranked":
        _context_budget(question)
    vector = await embed_query(client, question)
    if mode == "vector":
        return store.vector_search(vector)
    hits = store.hybrid_search(question, vector)
    if mode == "hybrid":
        return hits[:TOP_K]
    return await rerank(client, question, hits)
