import json

import httpx
import numpy as np
import pytest

from scripts import embed_documents as emb


def sample_chunks(n=3):
    return [{"chunk_id": f"chunk-{i}", "text": f"Synthetic text {i}", "status": "reviewed",
             "source": "synthetic.pdf", "section": "Synthetic data", "page": 1,
             "source_pages": [1]} for i in range(n)]


def fake_records(n):
    records = []
    for i in range(n):
        values = [0.0] * emb.DIMENSIONS
        values[i] = 2.0
        records.append(values)
    return records


def response_for(records, status=200):
    return httpx.Response(status, json={"success": True,
        "result": {"data": records, "shape": [len(records), emb.DIMENSIONS]}})


def client_for(records, status=200):
    def handler(request):
        return response_for(records, status)
    return httpx.Client(base_url="https://example.test/", transport=httpx.MockTransport(handler))


def test_request_and_response_order():
    def handler(request):
        assert str(request.url) == "https://example.test/" + emb.EMBED_URL
        body = json.loads(request.content)
        assert body == {"documents": ["a", "b"]}
        return response_for(fake_records(2))
    with httpx.Client(base_url="https://example.test/", transport=httpx.MockTransport(handler)) as client:
        v = emb.embed_batch(client, ["a", "b"])
    assert v.shape == (2, emb.DIMENSIONS)
    assert v.dtype == np.float32
    assert v[0, 0] == 1 and v[1, 1] == 1
    assert np.allclose(np.linalg.norm(v, axis=1), 1)


def test_query_mode():
    def handler(request):
        assert json.loads(request.content)["queries"] == ["synthetic question"]
        return response_for(fake_records(1))
    with httpx.Client(base_url="https://example.test/", transport=httpx.MockTransport(handler)) as client:
        assert emb.embed_batch(client, ["synthetic question"], "query").shape == (1, emb.DIMENSIONS)


@pytest.mark.parametrize("fault", ["count", "dimensions", "zero", "infinite"])
def test_invalid_response(fault):
    records = fake_records(2)
    if fault == "count":
        records.pop()
    elif fault == "dimensions":
        records[0] = [1.0]
    elif fault == "zero":
        records[0] = [0.0] * emb.DIMENSIONS
    else:
        records[0][0] = 1e300
    with client_for(records) as client, np.errstate(over="ignore"):
        with pytest.raises(ValueError):
            emb.embed_batch(client, ["a", "b"])


def test_http_failure(monkeypatch):
    monkeypatch.setattr(emb.time, "sleep", lambda _: None)
    with client_for([], 429) as client:
        with pytest.raises(RuntimeError, match="429"):
            emb.embed_batch(client, ["a"])


def test_batching():
    sizes = []
    def handler(request):
        n = len(json.loads(request.content)["documents"])
        sizes.append(n)
        return response_for(fake_records(n))
    with httpx.Client(base_url="https://example.test/", transport=httpx.MockTransport(handler)) as client:
        vectors = emb.embed_chunks(client, sample_chunks(51), progress=lambda _: None)
    assert sizes == [8, 8, 8, 8, 8, 8, 3]
    assert vectors.shape == (51, emb.DIMENSIONS)


def test_manifest_roundtrip(tmp_path):
    chunks = sample_chunks()
    p = tmp_path / "chunks.json"
    p.write_text(json.dumps(chunks))
    loaded, digest = emb.load_chunks(p)
    vectors = np.eye(3, emb.DIMENSIONS, dtype=np.float32)
    (tmp_path / "vectors.npy").write_bytes(b"previous-vectors")
    (tmp_path / "manifest.json").write_bytes(b"previous-manifest")
    vpath, mpath = emb.save_index(tmp_path, vectors, loaded, digest)
    manifest = json.loads(mpath.read_text())
    assert manifest["chunks_sha256"] == emb.sha256(p.read_bytes())
    assert manifest["vectors_sha256"] == emb.sha256(vpath.read_bytes())
    assert manifest["chunk_ids"] == [c["chunk_id"] for c in chunks]
    assert manifest["embedding_model"] == emb.EMBED_MODEL
    assert manifest["embedding_provider"] == "cloudflare_workers_ai"
    assert np.array_equal(np.load(vpath, allow_pickle=False), vectors)


def test_failed_validation_preserves_previous_files(tmp_path):
    p = tmp_path / "chunks.json"
    p.write_text(json.dumps(sample_chunks()), encoding="utf-8")
    chunks, sha = emb.load_chunks(p)
    previous = {tmp_path / "vectors.npy": b"previous-vectors",
                tmp_path / "manifest.json": b"previous-manifest"}
    for path, data in previous.items():
        path.write_bytes(data)
    with pytest.raises(ValueError, match="norms"):
        emb.save_index(tmp_path, np.zeros((3, emb.DIMENSIONS), dtype=np.float32), chunks, sha)
    assert {path: path.read_bytes() for path in previous} == previous
    assert sorted(path.name for path in tmp_path.iterdir()) == ["chunks.json", "manifest.json", "vectors.npy"]


def test_unreviewed_chunk_rejected(tmp_path):
    chunks = sample_chunks()
    chunks[0]["status"] = "needs a person to check"
    p = tmp_path / "chunks.json"
    p.write_text(json.dumps(chunks))
    with pytest.raises(ValueError, match="review"):
        emb.load_chunks(p)


def test_dry_run_and_authorization(tmp_path, monkeypatch):
    p = tmp_path / "chunks.json"
    p.write_text(json.dumps(sample_chunks()))
    def unexpected(*args, **kwargs):
        pytest.fail("No API client should be created")
    monkeypatch.setattr(emb.httpx, "Client", unexpected)
    assert emb.main(["--input", str(p), "--dry-run"]) == 0
    assert emb.main(["--input", str(p)]) == 1
    assert not (tmp_path / "vectors.npy").exists()
