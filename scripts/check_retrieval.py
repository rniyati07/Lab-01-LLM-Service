"""Validate the index or probe Cloudflare retrieval with synthetic inputs."""
import argparse
import asyncio
from pathlib import Path
import sys
import time

import httpx
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app.retrieval import (EMBED_URL, Hit, VectorStore, cloudflare_client_options,
                           embed_query, embedding_payload, parse_embeddings, rerank)  # noqa: E402

QUESTIONS = [
    "What is the normal advance reservation period?",
    "What is the free luggage allowance in AC First Class?",
    "Until which reservation chart can a boarding point be changed under the April 2026 circular?",
    "What is the capital of Canada?",
]


def show(label, hits):
    print(f"  {label} ({len(hits)}):")
    for h in hits:
        c = h.chunk
        score = h.rerank_score if h.rerank_score is not None else h.rrf_score if h.rrf_score is not None else h.vector_score
        print(f"    {c['chunk_id']} | {score:.6f} | {c['source']} | p.{','.join(map(str, c['source_pages']))} | {c['section']}")


async def live(store, questions):
    async with httpx.AsyncClient(**cloudflare_client_options(), timeout=httpx.Timeout(60, connect=10)) as client:
        for q in questions:
            print(f"\nQuestion: {q}")
            start = time.perf_counter()
            vector = await embed_query(client, q)
            baseline = store.vector_search(vector)
            candidates = store.hybrid_search(q, vector)
            final = await rerank(client, q, candidates)
            show("Vector only", baseline)
            show("Hybrid (RRF)", candidates[:5])
            show("Reranked", final)
            print(f"  Candidates: {len(candidates)} | best relevance score: {final[0].rerank_score:.6f} | elapsed: {time.perf_counter()-start:.2f}s")
            print("  No relevance gate applied; this is not an answer.")


async def synthetic():
    question = "What pan do I bake banana bread in?"
    passages = [
        "A marine telescope collects light from distant objects.",
        "Pour the banana bread batter into a greased loaf pan.",
    ]
    async with httpx.AsyncClient(**cloudflare_client_options(),
                                 timeout=httpx.Timeout(35, connect=5)) as client:
        start = time.perf_counter()
        response = await client.post(EMBED_URL, json=embedding_payload(passages, "passage"))
        vectors = parse_embeddings(response, len(passages))
        query = await embed_query(client, question)
        cosine = vectors @ query
        print(f"Embeddings: {vectors.shape}, relevant/irrelevant cosine "
              f"{cosine[1]:.6f}/{cosine[0]:.6f}, {time.perf_counter()-start:.3f}s")
        candidates = [Hit({"chunk_id": str(i), "text": passage}, float(cosine[i]))
                      for i, passage in enumerate(passages)]
        start = time.perf_counter()
        ranked = await rerank(client, question, candidates)
        print(f"Rerank: {[hit.rerank_score for hit in ranked]}, {time.perf_counter()-start:.3f}s")
        if cosine[1] <= cosine[0] or ranked[0].chunk["chunk_id"] != "1":
            raise RuntimeError("Synthetic relevance ordering failed")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--index", type=Path, default=ROOT / "data/parsed")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--live", action="store_true")
    mode.add_argument("--synthetic", action="store_true")
    parser.add_argument("--confirm-source-use", action="store_true")
    parser.add_argument("--question", action="append", help="Override smoke questions (repeatable)")
    args = parser.parse_args()
    try:
        if args.synthetic:
            load_dotenv(ROOT / ".env", override=False)
            return asyncio.run(synthetic())
        store = VectorStore(args.index)
        print(f"Index validated: {len(store.chunks)} chunks | {store.vectors.shape} | {store.vectors.dtype}")
        print("Manifest, IDs, file hashes and unit norms: PASS")
        if not args.live:
            print("Offline validation passed. No API calls.")
            return 0
        if not args.confirm_source_use:
            raise ValueError("Confirm permitted external processing before live reranking")
        load_dotenv(ROOT / ".env", override=False)
        asyncio.run(live(store, args.question or QUESTIONS))
        return 0
    except httpx.RequestError as exc:
        print(f"Connection failed: {type(exc).__name__}", file=sys.stderr)
    except (ValueError, RuntimeError, OSError, TypeError, AttributeError, KeyError) as exc:
        print(f"Retrieval check failed: {type(exc).__name__}: {str(exc)[:200]}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
