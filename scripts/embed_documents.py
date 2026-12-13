"""Build a local NVIDIA vector index from reviewed M2 chunks."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import time

import httpx
import numpy as np
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
MODEL = "nvidia/nemotron-3.5-embed-1b"
URL = "https://integrate.api.nvidia.com/v1/embeddings"
DIMENSIONS = 2048
BATCH_SIZE = 8


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def load_chunks(path):
    raw = path.read_bytes()
    chunks = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(chunks, list) or not chunks:
        raise ValueError("Expected a nonempty list of chunks")
    ids = set()
    for c in chunks:
        if not isinstance(c, dict):
            raise ValueError("Invalid chunk record")
        cid = c.get("chunk_id")
        if not isinstance(cid, str) or not cid or cid in ids:
            raise ValueError("Missing or duplicate chunk ID")
        ids.add(cid)
        if c.get("status") != "reviewed":
            raise ValueError(f"Chunk needs review: {cid}")
        if not isinstance(c.get("text"), str) or not c["text"].strip():
            raise ValueError(f"Missing chunk text: {cid}")
    return chunks, sha256(raw)


def embed_batch(client, texts, input_type="passage"):
    if input_type not in ("passage", "query") or not texts:
        raise ValueError("Expected nonempty texts and valid input_type")
    response = client.post(URL, json={
        "model": MODEL, "input": texts, "input_type": input_type,
        "encoding_format": "float", "dimensions": DIMENSIONS,
        "truncate": "NONE",
    })
    if not response.is_success:
        # Do not print provider bodies, document text or credentials.
        raise RuntimeError(f"NVIDIA embedding request failed: HTTP {response.status_code}")
    payload = response.json()
    if payload.get("model") not in (None, MODEL):
        raise ValueError("Unexpected response model")
    records = payload.get("data")
    if not isinstance(records, list) or len(records) != len(texts):
        raise ValueError("Embedding count mismatch")
    by_index = {}
    for record in records:
        index = record.get("index")
        if type(index) is not int or not 0 <= index < len(texts) or index in by_index:
            raise ValueError("Missing, duplicate or invalid embedding index")
        by_index[index] = record.get("embedding")
    vectors = np.asarray([by_index[i] for i in range(len(texts))], dtype=np.float32)
    if vectors.shape != (len(texts), DIMENSIONS):
        raise ValueError(f"Unexpected embedding shape: {vectors.shape}")
    if not np.isfinite(vectors).all():
        raise ValueError("Non-finite embedding value")
    norms = np.linalg.norm(vectors.astype(np.float64), axis=1)
    if np.any(norms <= 0) or not np.isfinite(norms).all():
        raise ValueError("Invalid embedding norm")
    return (vectors / norms[:, None]).astype(np.float32)


def embed_chunks(client, chunks, batch_size=BATCH_SIZE, progress=print):
    if not 1 <= batch_size <= BATCH_SIZE:
        raise ValueError(f"Batch size must be 1–{BATCH_SIZE}")
    batches = []
    for start in range(0, len(chunks), batch_size):
        end = min(start + batch_size, len(chunks))
        batches.append(embed_batch(client, [c["text"] for c in chunks[start:end]]))
        progress(f"Embedded {end}/{len(chunks)} chunks")
    return np.concatenate(batches, axis=0)


def save_index(output_dir, vectors, chunks, chunk_hash):
    # Save only after all requests have passed validation. Manifest is written last.
    output_dir.mkdir(parents=True, exist_ok=True)
    vector_path = output_dir / "vectors.npy"
    manifest_path = output_dir / "manifest.json"
    temp_vector = output_dir / "vectors.tmp.npy"
    temp_manifest = output_dir / "manifest.tmp.json"
    np.save(temp_vector, vectors, allow_pickle=False)
    manifest = {
        "schema_version": 1, "embedding_model": MODEL, "dimensions": DIMENSIONS,
        "input_type": "passage", "normalized": True, "dtype": str(vectors.dtype),
        "chunk_count": len(chunks), "chunk_ids": [c["chunk_id"] for c in chunks],
        "chunks_sha256": chunk_hash, "vectors_sha256": sha256(temp_vector.read_bytes()),
    }
    temp_manifest.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    temp_vector.replace(vector_path)
    temp_manifest.replace(manifest_path)
    return vector_path, manifest_path


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=ROOT / "data/parsed/chunks.json")
    parser.add_argument("--batch-size", type=int, choices=range(1, BATCH_SIZE + 1), default=BATCH_SIZE)
    parser.add_argument("--dry-run", action="store_true", help="Validate input without API calls")
    parser.add_argument("--confirm-source-use", action="store_true", help="Confirm you are authorized to send these summaries to NVIDIA")
    args = parser.parse_args(argv)
    try:
        chunks, chunk_hash = load_chunks(args.input)
        print(f"Model: {MODEL}\nChunks: {len(chunks)}\nExpected shape: ({len(chunks)}, {DIMENSIONS})")
        print(f"Planned batches: {(len(chunks) + args.batch_size - 1) // args.batch_size}")
        if args.dry_run:
            print("Dry run passed. No API calls or output files.")
            return 0
        if not args.confirm_source_use:
            raise ValueError("External processing authorization must be confirmed before sending document content. Use --dry-run for offline validation.")
        load_dotenv(ROOT / ".env", override=False)
        key = os.getenv("NVIDIA_API_KEY", "").strip()
        if not key:
            raise ValueError("NVIDIA_API_KEY is missing")
        start = time.perf_counter()
        with httpx.Client(headers={"Authorization": f"Bearer {key}"}, timeout=httpx.Timeout(60, connect=10)) as client:
            vectors = embed_chunks(client, chunks, args.batch_size)
        # Refuse to associate results with a changed source file.
        if sha256(args.input.read_bytes()) != chunk_hash:
            raise ValueError("Chunks changed during embedding; run again")
        paths = save_index(args.input.parent, vectors, chunks, chunk_hash)
        print(f"Vector shape: {vectors.shape}\nDtype: {vectors.dtype}")
        print(f"Finite values: {bool(np.isfinite(vectors).all())}")
        print(f"Unit norms: {bool(np.allclose(np.linalg.norm(vectors, axis=1), 1, atol=1e-5))}")
        print(f"Elapsed: {time.perf_counter() - start:.2f} seconds")
        for path in paths:
            print(f"Saved: {path}")
        return 0
    except httpx.RequestError as exc:
        print(f"Embedding connection failed ({type(exc).__name__}).", file=sys.stderr)
    except (ValueError, RuntimeError, OSError, TypeError, AttributeError) as exc:
        # Validation errors contain no API key; malformed payloads may contain text.
        print(f"Embedding failed: {type(exc).__name__}: {str(exc)[:200]}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
