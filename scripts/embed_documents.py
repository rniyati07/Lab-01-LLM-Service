"""Build and validate the Cloudflare vector index from reviewed M2 chunks."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile
import time

import httpx
import numpy as np
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
if __package__ in ("", None):
    sys.path.insert(0, str(ROOT))

from app.retrieval import (DIMENSIONS, EMBED_MODEL, EMBED_URL, VectorStore,
                           cloudflare_client_options, embedding_payload, parse_embeddings)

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
    body = embedding_payload(texts, input_type)
    for attempt in range(3):
        response = client.post(EMBED_URL, json=body)
        retry_after = response.headers.get("Retry-After", "")
        delay = int(retry_after) if retry_after.isascii() and retry_after.isdecimal() else 5
        if response.status_code != 429 or attempt == 2 or delay > 45:
            return parse_embeddings(response, len(texts))
        time.sleep(delay)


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
    """Validate the complete new index first, then replace the existing files."""
    if vectors.shape != (len(chunks), DIMENSIONS) or vectors.dtype != np.float32:
        raise ValueError("Unexpected vector shape or dtype")
    paths = (output_dir / "vectors.npy", output_dir / "manifest.json")
    chunk_file = output_dir / "chunks.json"
    with tempfile.TemporaryDirectory(prefix=".index-stage-", dir=output_dir) as work:
        stage = Path(work)
        shutil.copyfile(chunk_file, stage / "chunks.json")
        if sha256((stage / "chunks.json").read_bytes()) != chunk_hash:
            raise ValueError("Chunks changed during embedding; run again")
        np.save(stage / paths[0].name, vectors, allow_pickle=False)
        manifest = {
            "schema_version": 1, "embedding_provider": "cloudflare_workers_ai",
            "embedding_model": EMBED_MODEL, "dimensions": int(vectors.shape[1]),
            "input_type": "passage", "normalized": True, "dtype": str(vectors.dtype),
            "chunk_count": len(chunks), "chunk_ids": [c["chunk_id"] for c in chunks],
            "chunks_sha256": chunk_hash, "vectors_sha256": sha256((stage / paths[0].name).read_bytes()),
        }
        (stage / paths[1].name).write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        VectorStore(stage)
        lock = output_dir / ".index-write.lock"
        with lock.open("x", encoding="utf-8"):
            pass
        try:
            if sha256(chunk_file.read_bytes()) != chunk_hash:
                raise ValueError("Chunks changed during validation; run again")
            backups = {}
            for path in paths:
                if path.exists():
                    backups[path] = stage / f"previous-{path.name}"
                    shutil.copyfile(path, backups[path])
            replaced = []
            try:
                for path in paths:
                    (stage / path.name).replace(path)
                    replaced.append(path)
                VectorStore(output_dir)
            except BaseException:
                for path in reversed(replaced):
                    if path in backups:
                        backups[path].replace(path)
                    else:
                        path.unlink()
                raise
        finally:
            lock.unlink()
    return paths


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=ROOT / "data/parsed/chunks.json")
    parser.add_argument("--batch-size", type=int, choices=range(1, BATCH_SIZE + 1), default=BATCH_SIZE)
    parser.add_argument("--dry-run", action="store_true", help="Validate input without API calls")
    parser.add_argument("--confirm-source-use", action="store_true", help="Confirm the chunks may be sent to Cloudflare")
    args = parser.parse_args(argv)
    try:
        chunks, chunk_hash = load_chunks(args.input)
        for chunk in chunks:
            embedding_payload([chunk["text"]], "passage")
        print(f"Model: {EMBED_MODEL}\nChunks: {len(chunks)}\nExpected shape: ({len(chunks)}, {DIMENSIONS})")
        print(f"Planned batches: {(len(chunks) + args.batch_size - 1) // args.batch_size}")
        if args.dry_run:
            print("Dry run passed. No API calls or output files.")
            return 0
        if not args.confirm_source_use:
            raise ValueError("External processing authorization must be confirmed before sending document content. Use --dry-run for offline validation.")
        load_dotenv(ROOT / ".env", override=False)
        start = time.perf_counter()
        with httpx.Client(**cloudflare_client_options(), timeout=httpx.Timeout(60, connect=10)) as client:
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
