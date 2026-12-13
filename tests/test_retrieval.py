import asyncio
import hashlib
import json
import unicodedata

import httpx
import numpy as np
import pytest

from app.retrieval import (BM25, DIMENSIONS, EMBED_MODEL,
                           VectorStore, embed_query, reciprocal_rank_fusion,
                           rerank, retrieve)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


ACCOUNT_URL = "https://api.cloudflare.com/client/v4/accounts/test-account/"


def workers_ai_result(result):
    return httpx.Response(200, json={"success": True, "result": result, "errors": [], "messages": []})


def mock_client(handler):
    return httpx.AsyncClient(base_url=ACCOUNT_URL, transport=httpx.MockTransport(handler))


@pytest.fixture
def index(tmp_path):
    chunks = [{"chunk_id": f"c{i}", "source": "rail.pdf", "section": topic,
               "text": text, "page": i + 1, "source_pages": [i + 1], "status": "reviewed"}
              for i, (topic, text) in enumerate([
                  ("Luggage", "AC First Class luggage allowance 70 kg"),
                  ("Booking", "advance reservation period 60 days"),
                  ("Boarding", "boarding point change second chart"),
              ])]
    (tmp_path / "chunks.json").write_text(json.dumps(chunks), encoding="utf-8")
    np.save(tmp_path / "vectors.npy", np.eye(3, DIMENSIONS, dtype=np.float32), allow_pickle=False)
    m = {"schema_version": 1, "embedding_model": EMBED_MODEL, "dimensions": DIMENSIONS,
         "input_type": "passage", "normalized": True, "dtype": "float32", "chunk_count": 3,
         "chunk_ids": [c["chunk_id"] for c in chunks], "chunks_sha256": digest(tmp_path / "chunks.json"),
         "vectors_sha256": digest(tmp_path / "vectors.npy")}
    (tmp_path / "manifest.json").write_text(json.dumps(m), encoding="utf-8")
    return tmp_path


def test_load(index):
    store = VectorStore(index)
    assert store.vectors.shape == (3, DIMENSIONS)
    assert not store.vectors.flags.writeable


@pytest.mark.parametrize("field,value", [("embedding_model", "nvidia/nemotron-3.5-embed-1b"), ("chunk_ids", ["c1", "c0", "c2"]), ("input_type", "query")])
def test_manifest_mismatch(index, field, value):
    p = index / "manifest.json"
    m = json.loads(p.read_text()); m[field] = value; p.write_text(json.dumps(m))
    with pytest.raises(ValueError, match=field):
        VectorStore(index)


def test_chunk_tamper(index):
    p = index / "chunks.json"; p.write_text(p.read_text() + "\n")
    with pytest.raises(ValueError, match="chunks_sha256"):
        VectorStore(index)


def test_vector_tamper(index):
    p = index / "vectors.npy"; p.write_bytes(p.read_bytes() + b"x")
    with pytest.raises(ValueError, match="vectors_sha256"):
        VectorStore(index)


def test_invalid_norm(index):
    p = index / "vectors.npy"; np.save(p, np.zeros((3, DIMENSIONS), dtype=np.float32))
    mpath = index / "manifest.json"; m = json.loads(mpath.read_text()); m["vectors_sha256"] = digest(p); mpath.write_text(json.dumps(m))
    with pytest.raises(ValueError, match="norms"):
        VectorStore(index)


def test_bm25():
    bm = BM25(["luggage allowance 70 kg", "reservation 60 days", "train"])
    assert bm.scores("LUGGAGE 70")[0] > 0
    assert list(bm.scores("LUGGAGE 70")[1:]) == [0, 0]
    assert not bm.scores("unseen").any()


def test_cosine(index):
    store = VectorStore(index)
    q = np.eye(1, DIMENSIONS, k=1, dtype=np.float32)[0] * 3
    hit = store.vector_search(q)[0]
    assert hit.chunk["chunk_id"] == "c1" and hit.vector_score == pytest.approx(1)


def test_zero_query(index):
    with pytest.raises(ValueError, match="norm"):
        VectorStore(index).vector_search(np.zeros(DIMENSIONS))


def test_rrf():
    order, scores = reciprocal_rank_fusion([0, 1, 2], [1, 3], limit=3)
    assert order == [1, 0, 3]
    assert scores[1] == pytest.approx(1/62 + 1/61)


def test_no_keyword_match(index):
    store = VectorStore(index)
    q = store.vectors[2]
    hits = store.hybrid_search("unseenword", q)
    assert hits[0].chunk["chunk_id"] == "c2"
    assert hits[0].rrf_score == pytest.approx(1/61)


def test_hybrid(index):
    store = VectorStore(index)
    hits = store.hybrid_search("luggage allowance", store.vectors[0])
    assert hits[0].chunk["chunk_id"] == "c0"
    assert len({h.chunk["chunk_id"] for h in hits}) == 3
    assert hits[0].bm25_score > 0


def test_query_and_rerank_contract(index):
    store = VectorStore(index)
    calls = []

    def handler(request):
        payload = json.loads(request.content)
        calls.append(payload)
        if len(calls) == 1:
            assert str(request.url) == ACCOUNT_URL + "ai/run/@cf/qwen/qwen3-embedding-0.6b"
            assert payload == {"queries": ["luggage"]}
            return workers_ai_result({"data": [store.vectors[0].tolist()], "shape": [1, 1024]})
        assert str(request.url) == ACCOUNT_URL + "ai/run/@cf/baai/bge-reranker-base"
        assert payload == {"query": "luggage", "top_k": 3,
                           "contexts": [{"text": chunk["text"]} for chunk in store.chunks]}
        return workers_ai_result({"response": [
            {"id": 1, "score": -3.9}, {"id": 2, "score": -3.2}, {"id": 0, "score": -3.8}]})

    async def run():
        async with mock_client(handler) as client:
            return await retrieve(store, client, "luggage")

    hits = asyncio.run(run())
    assert [h.rerank_score for h in hits] == [-3.2, -3.8, -3.9]
    assert hits[0].chunk["chunk_id"] == "c2"
    assert len(calls) == 2


@pytest.mark.parametrize("rows", [
    [{"id": 0, "score": -3}],
    [{"id": 0, "score": -3}, {"id": 0, "score": -4}, {"id": 2, "score": -5}],
    [{"id": 0, "score": "bad"}, {"id": 1, "score": -4}, {"id": 2, "score": -5}],
    [{"id": True, "score": -3}, {"id": 0, "score": -4}, {"id": 2, "score": -5}],
    [{"id": 0, "score": -3}, {"id": 3, "score": -4}, {"id": 2, "score": -5}],
    [[], {"id": 1, "score": -4}, {"id": 2, "score": -5}],
])
def test_invalid_rerank(index, rows):
    store = VectorStore(index)
    hits = store.hybrid_search("luggage", store.vectors[0])

    async def run():
        async with mock_client(lambda r: workers_ai_result({"response": rows})) as client:
            await rerank(client, "luggage", hits)

    with pytest.raises(ValueError, match="[Rr]eranking"):
        asyncio.run(run())


def test_http_failure():
    async def run():
        async with mock_client(lambda r: httpx.Response(429, text="private provider body")) as client:
            await embed_query(client, "question")

    with pytest.raises(RuntimeError, match="Cloudflare.*429") as err:
        asyncio.run(run())
    assert "private provider body" not in str(err.value)


def test_workers_ai_failure_envelope():
    async def run():
        response = httpx.Response(200, json={"success": False, "result": None,
            "errors": [{"code": 5000, "message": "private provider body"}], "messages": []})
        async with mock_client(lambda r: response) as client:
            await embed_query(client, "question")

    with pytest.raises(RuntimeError, match="Cloudflare") as err:
        asyncio.run(run())
    assert "private provider body" not in str(err.value)


@pytest.mark.parametrize("problem", ["shape", "count", "dimension", "zero", "string", "nonfinite"])
def test_invalid_embedding_response(problem):
    vector = [2] + [0] * 1023
    result = {"data": [vector], "shape": [1, 1024]}
    if problem == "shape":
        result["shape"] = [1024]
    elif problem == "count":
        result["data"].append(vector)
    elif problem == "dimension":
        vector.pop()
    elif problem == "zero":
        vector[0] = 0
    elif problem == "string":
        vector[0] = "2"
    elif problem == "nonfinite":
        vector[0] = float("inf")
    response = httpx.Response(200, content=json.dumps({"success": True, "result": result}))

    async def run():
        async with mock_client(lambda r: response) as client:
            return await embed_query(client, "question")

    with pytest.raises(ValueError, match="[Ee]mbedding"):
        asyncio.run(run())


def test_query_embeddings_are_normalized_float32():
    vector = [3, 4] + [0] * 1022

    async def run():
        async with mock_client(lambda r: workers_ai_result({"data": [vector], "shape": [1, 1024]})) as client:
            return await embed_query(client, "question")

    embedding = asyncio.run(run())
    assert embedding.dtype == np.float32
    assert embedding[:2] == pytest.approx([0.6, 0.8])
    assert np.linalg.norm(embedding) == pytest.approx(1)


def test_overlong_embedding_input_fails_before_any_request():
    async def run():
        async with mock_client(lambda r: pytest.fail("Unexpected inference request")) as client:
            return await embed_query(client, "\ufdfa" * 1000)

    with pytest.raises(ValueError, match="Embedding input is too long"):
        asyncio.run(run())


def test_vector_baseline_no_rerank(index):
    store = VectorStore(index)

    def handler(request):
        assert request.url.path.endswith("/ai/run/@cf/qwen/qwen3-embedding-0.6b")
        return workers_ai_result({"data": [store.vectors[1].tolist()], "shape": [1, 1024]})

    async def run():
        async with mock_client(handler) as client:
            return await retrieve(store, client, "reservation", mode="vector")

    assert asyncio.run(run())[0].chunk["chunk_id"] == "c1"


def test_full_top20_top5(tmp_path):
    chunks = [{"chunk_id": f"c{i}", "source": "rail.pdf", "section": "Booking",
               "text": f"reservation rule {i}", "page": 1, "source_pages": [1], "status": "reviewed"}
              for i in range(51)]
    (tmp_path / "chunks.json").write_text(json.dumps(chunks), encoding="utf-8")
    np.save(tmp_path / "vectors.npy", np.eye(51, DIMENSIONS, dtype=np.float32), allow_pickle=False)
    m = {"schema_version": 1, "embedding_model": EMBED_MODEL, "dimensions": DIMENSIONS,
         "input_type": "passage", "normalized": True, "dtype": "float32", "chunk_count": 51,
         "chunk_ids": [c["chunk_id"] for c in chunks], "chunks_sha256": digest(tmp_path / "chunks.json"),
         "vectors_sha256": digest(tmp_path / "vectors.npy")}
    (tmp_path / "manifest.json").write_text(json.dumps(m))
    store = VectorStore(tmp_path)
    candidates = store.hybrid_search("reservation", store.vectors[0])
    assert len(candidates) == 20

    def handler(request):
        payload = json.loads(request.content)
        assert len(payload["contexts"]) == payload["top_k"] == 20
        return workers_ai_result({"response": [{"id": i, "score": -20 + i} for i in range(20)]})

    async def run():
        async with mock_client(handler) as client:
            return await rerank(client, "reservation", candidates)

    hits = asyncio.run(run())
    assert [h.chunk["chunk_id"] for h in hits] == [c.chunk["chunk_id"] for c in candidates[-5:][::-1]]
    assert [h.rerank_score for h in hits] == [-1, -2, -3, -4, -5]


def test_rerank_scores_every_window_and_returns_original_chunks(index):
    store = VectorStore(index)
    hits = store.hybrid_search("luggage", store.vectors[0])
    long_text = "".join(f" Window {i:03d} with café, रेल and \ufdfa." for i in range(200)) + " tail evidence"
    hits[2].chunk["text"] = long_text
    windows = []
    request_count = 0

    def handler(request):
        nonlocal request_count
        request_count += 1
        payload = json.loads(request.content)
        contexts = [c["text"] for c in payload["contexts"]]
        assert 1 <= len(contexts) == payload["top_k"] <= 20
        rows = []
        for i, context in enumerate(contexts):
            pair = unicodedata.normalize("NFKC", payload["query"] + context)
            assert len(pair.encode("utf-8")) < 512
            if context in long_text:
                windows.append(context)
            rows.append({"id": i, "score": 7 if context.endswith("tail evidence") else 1})
        return workers_ai_result({"response": rows[::-1]})

    async def run():
        async with mock_client(handler) as client:
            return await rerank(client, "luggage", hits)

    reranked = asyncio.run(run())
    assert request_count > 1
    assert long_text.startswith(windows[0])
    start = 0
    end = len(windows[0])
    for window in windows[1:]:
        start = long_text.index(window, start + 1)
        assert start < end < start + len(window)
        end = start + len(window)
    assert end == len(long_text)
    assert [hit.chunk for hit in reranked] == [hits[2].chunk, hits[0].chunk, hits[1].chunk]
    assert [hit.rerank_score for hit in reranked] == [7, 1, 1]


def test_overlong_reranking_query_fails_before_any_request(index):
    store = VectorStore(index)

    async def run():
        async with mock_client(lambda r: pytest.fail("Unexpected inference request")) as client:
            return await retrieve(store, client, "रेल" * 100)

    with pytest.raises(ValueError, match="query is too long"):
        asyncio.run(run())
