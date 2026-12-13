"""Create local, citation-ready chunks from the reviewed M2 corpus (stdlib only)."""
import argparse
import json
from collections import Counter
from pathlib import Path

CHUNK_WORDS = 120
OVERLAP_WORDS = 30


def split_text(text):
    """Split a section into word windows, without a redundant final window."""
    words = text.split()
    start = 0
    while start < len(words):
        end = min(start + CHUNK_WORDS, len(words))
        yield " ".join(words[start:end])
        if end == len(words):
            break
        start = end - OVERLAP_WORDS


def build_chunks(corpus):
    pages = corpus["pages"]
    by_page = {(p["source"], p["page"]): p for p in pages}
    if not pages or len(by_page) != len(pages):
        raise ValueError("Empty corpus or duplicate source-page records")
    chunks = []
    for page in pages:
        source, anchor = page["source"], page["page"]
        if page["status"] != "reviewed":
            raise ValueError(f"Review required before chunking: {source}, page {anchor}")
        for block_index, block in enumerate(page["blocks"], 1):
            kind = block["type"]
            title = block["title"].strip()
            body = block["text"].strip()
            source_pages = block["source_pages"]
            if (not source_pages or anchor not in source_pages
                    or source_pages != sorted(set(source_pages))
                    or any((source, n) not in by_page for n in source_pages)):
                raise ValueError(f"Invalid page references: {source}, block {block_index}")
            if not body:
                raise ValueError(f"Empty block: {source}, page {anchor}, block {block_index}")
            status = ("needs a person to check" if sum(c.isalpha() for c in title) < 3
                      else "reviewed")
            if kind == "table":
                rows = block["rows"]
                if (not rows or not rows[0]
                        or any(len(row) != len(rows[0]) for row in rows)):
                    raise ValueError(f"Non-rectangular or empty table: {source}, {title}")
                # Keep all table rows and notes in one chunk. Do not apply word limits.
                expected = "\n".join(" | ".join(row) for row in rows)
                notes = block.get("table_notes", "").strip()
                if notes:
                    expected += "\n" + notes
                if body != expected:
                    raise ValueError(f"Table text/rows mismatch: {source}, {title}")
                pieces = [body]
            elif kind == "text":
                pieces = split_text(body)
            else:
                raise ValueError(f"Unknown block type: {kind}")
            header = (f"Document: {source}\nSection: {title}\n"
                      f"PDF page(s): {', '.join(map(str, source_pages))}")
            for part, piece in enumerate(pieces, 1):
                chunk = {
                    "chunk_id": f"chunk-{len(chunks) + 1:04d}",
                    "source": source,
                    "source_url": page.get("source_url"),
                    "section": title,
                    "page": anchor,
                    "source_pages": source_pages,
                    "printed_pages": [by_page[(source, n)].get("printed_page")
                                      for n in source_pages],
                    "page_type": page["page_type"],
                    "parser": page["parser"],
                    "type": kind,
                    "block_index": block_index,
                    "part": part,
                    "word_count": len(piece.split()),
                    "header": header,
                    "body": piece,
                    "text": header + "\n\n" + piece,
                    "status": status,
                    "content_form": "normalized factual summary; not verbatim",
                    "indexing_status": page["indexing_status"],
                    "review_note": page.get("review_note", ""),
                }
                if kind == "table":
                    chunk["rows"] = rows
                    chunk["table_notes"] = notes
                chunks.append(chunk)
    if not chunks:
        raise ValueError("No chunks generated")
    return chunks


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path,
                        default=Path("data/parsed/tag2026/parsed_pages_final.json"))
    parser.add_argument("--output", type=Path,
                        default=Path("data/parsed/tag2026/chunks.json"))
    args = parser.parse_args()
    if args.input.resolve() == args.output.resolve():
        parser.error("Input and output must be different files")
    corpus = json.loads(args.input.read_text(encoding="utf-8-sig"))
    chunks = build_chunks(corpus)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(chunks, ensure_ascii=False, indent=2) + "\n",
                           encoding="utf-8")
    counts = Counter(c["type"] for c in chunks)
    text_counts = Counter(c["page_type"] for c in chunks if c["type"] == "text")
    print(f"Documents: {len({p['source'] for p in corpus['pages']})}")
    print(f"Reviewed pages: {len(corpus['pages'])}")
    print(f"Total chunks: {len(chunks)}")
    print(f"Text chunks: {counts['text']} (including {text_counts['scan']} genuine scan chunks)")
    print(f"Table chunks: {counts['table']}")
    print(f"Maximum text words: {max((c['word_count'] for c in chunks if c['type'] == 'text'), default=0)}")
    print(f"Maximum table words: {max((c['word_count'] for c in chunks if c['type'] == 'table'), default=0)}")
    print(f"Multi-page chunks: {sum(len(c['source_pages']) > 1 for c in chunks)}")
    print(f"Title review flags: {sum(c['status'] != 'reviewed' for c in chunks)}")
    print(f"Saved: {args.output}")
    print("Local only: source reuse/external processing review still pending.")


if __name__ == "__main__":
    main()
