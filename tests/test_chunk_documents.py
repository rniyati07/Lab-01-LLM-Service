"""Offline tests for M2 chunking. No source PDFs or API keys required."""
from copy import deepcopy

import pytest

from scripts.chunk_documents import build_chunks, split_text


def sample_corpus():
    text = " ".join(f"word{i}" for i in range(210))
    rows = [["Class", "Allowance"], ["Sleeper", "40 kg"]]
    return {"pages": [
        {"source": "sample.pdf", "page": 1, "page_type": "table",
         "status": "reviewed", "parser": "test", "printed_page": 101,
         "indexing_status": "local_only", "blocks": [
             {"type": "text", "title": "Booking information", "text": text,
              "source_pages": [1]},
             {"type": "table", "title": "Luggage allowance", "rows": rows,
              "text": "Class | Allowance\nSleeper | 40 kg\nExample note.",
              "table_notes": "Example note.", "source_pages": [1, 2]},
         ]},
        {"source": "sample.pdf", "page": 2, "page_type": "table",
         "status": "reviewed", "parser": "test", "printed_page": 102,
         "indexing_status": "local_only", "blocks": [
             {"type": "text", "title": "Short section", "text": "Keep this intact.",
              "source_pages": [2]},
         ]},
    ]}


@pytest.mark.parametrize("size,expected", [(1, [1]), (120, [120]),
                                             (121, [120, 31]), (210, [120, 120]),
                                             (211, [120, 120, 31])])
def test_window_sizes_and_overlap(size, expected):
    words = [str(i) for i in range(size)]
    parts = [part.split() for part in split_text(" ".join(words))]
    assert [len(part) for part in parts] == expected
    for first, second in zip(parts, parts[1:]):
        assert first[-30:] == second[:30]
    rebuilt = parts[0] + [word for part in parts[1:] for word in part[30:]]
    assert rebuilt == words


def test_metadata_and_table_preservation():
    corpus = sample_corpus()
    chunks = build_chunks(corpus)
    assert len(chunks) == 4
    assert len({c["chunk_id"] for c in chunks}) == 4
    assert all(c["text"] == c["header"] + "\n\n" + c["body"] for c in chunks)
    table = next(c for c in chunks if c["type"] == "table")
    block = corpus["pages"][0]["blocks"][1]
    assert table["body"] == block["text"]
    assert table["rows"] == block["rows"]
    assert table["source_pages"] == [1, 2]
    assert table["printed_pages"] == [101, 102]
    assert table["indexing_status"] == "local_only"
    assert chunks[-1]["body"] == "Keep this intact."
    assert build_chunks(deepcopy(corpus)) == chunks


def test_long_table_is_never_split():
    corpus = sample_corpus()
    block = corpus["pages"][0]["blocks"][1]
    block["rows"].append(["Other", " ".join(["value"] * 150)])
    block["text"] = "\n".join(" | ".join(row) for row in block["rows"]) + "\nExample note."
    tables = [c for c in build_chunks(corpus) if c["type"] == "table"]
    assert len(tables) == 1
    assert tables[0]["word_count"] > 120
    assert tables[0]["body"] == block["text"]


@pytest.mark.parametrize("title", ["5", "AB", ""])
def test_bad_title_is_flagged_not_dropped(title):
    corpus = sample_corpus()
    corpus["pages"][1]["blocks"][0]["title"] = title
    chunks = build_chunks(corpus)
    assert len(chunks) == 4
    assert chunks[-1]["status"] == "needs a person to check"


def test_unknown_source_page_rejected():
    corpus = sample_corpus()
    corpus["pages"][0]["blocks"][1]["source_pages"] = [1, 3]
    with pytest.raises(ValueError, match="Invalid page references"):
        build_chunks(corpus)


def test_unreviewed_page_rejected():
    corpus = sample_corpus()
    corpus["pages"][0]["status"] = "needs a person to check"
    with pytest.raises(ValueError, match="Review required"):
        build_chunks(corpus)
