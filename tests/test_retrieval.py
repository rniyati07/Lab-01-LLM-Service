import asyncio
import hashlib
import json

import httpx
import numpy as np
import pytest

from app.retrieval import (BM25, DIMENSIONS, EMBED_MODEL, RERANK_MODEL,
                           VectorStore, embed_query, reciprocal_rank_fusion,
                           rerank, retrieve)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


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


@pytest.mark.parametrize("field,value", [("embedding_model", "wrong"), ("chunk_ids", ["c1", "c0", "c2"]), ("input_type", "query")])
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
        payload = json.loads(request.content); calls.append(payload)
        if "embeddings" in str(request.url):
            assert payload["model"] == EMBED_MODEL and payload["input_type"] == "query"
            return httpx.Response(200, json={"data": [{"index": 0, "embedding": store.vectors[0].tolist()}]})
        assert payload["model"] == RERANK_MODEL and payload["query"] == {"text": "luggage"}
        assert len(payload["passages"]) == 3
        return httpx.Response(200, json={"rankings": [{"index": 1, "logit": -3.9}, {"index": 2, "logit": -3.2}, {"index": 0, "logit": -3.8}]})
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await retrieve(store, client, "luggage")
    hits = asyncio.run(run())
    assert [h.rerank_score for h in hits] == [-3.2, -3.8, -3.9]
    assert hits[0].chunk["chunk_id"] == "c2"
    assert len(calls) == 2


@pytest.mark.parametrize("rows", [[{"index": 0, "logit": -3}], [{"index": 0,"logit": -3}, {"index": 0,"logit": -4}, {"index": 2,"logit": -5}], [{"index": 0,"logit": "bad"}, {"index": 1,"logit": -4}, {"index": 2,"logit": -5}]])
def test_invalid_rerank(index, rows):
    store = VectorStore(index); hits = store.hybrid_search("luggage", store.vectors[0])
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"rankings": rows}))) as client:
            await rerank(client, "luggage", hits)
    with pytest.raises(ValueError): asyncio.run(run())


def test_http_failure():
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(429))) as client:
            await embed_query(client, "question")
    with pytest.raises(RuntimeError, match="429"): asyncio.run(run())


def test_vector_baseline_no_rerank(index):
    store = VectorStore(index)
    def handler(request):
        assert "embeddings" in str(request.url)
        return httpx.Response(200, json={"data": [{"index": 0,"embedding": store.vectors[1].tolist()}]})
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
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
        assert len(json.loads(request.content)["passages"]) == 20
        return httpx.Response(200, json={"rankings": [{"index": i, "logit": -20 + i} for i in range(20)]})
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await rerank(client, "reservation", candidates)
    hits = asyncio.run(run())
    assert [h.chunk["chunk_id"] for h in hits] == [c.chunk["chunk_id"] for c in candidates[-5:][::-1]]
    assert [h.rerank_score for h in hits] == [-1, -2, -3, -4, -5]
