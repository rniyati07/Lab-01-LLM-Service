"""Offline checks for the golden-set evaluation protocol."""
import asyncio
from collections import Counter
import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from app.answer import ABSTAIN
from app.retrieval import EMBED_URL, Hit
import eval as evaluation
from eval import MeasuredClient, STAGES, calibrate, evaluate, grade, run, select_questions, summarize


def dataset():
    return [
        {"id": f"{kind}-{number}", "category": kind}
        for kind, count in (("text", 12), ("table", 6), ("scan", 6), ("unanswerable", 6))
        for number in range(count)
    ]


def test_subset_is_representative_and_repeatable():
    chosen = select_questions(dataset(), 10)
    assert chosen == select_questions(list(reversed(dataset())), 10)
    assert Counter(row["category"] for row in chosen) == {
        "text": 4, "table": 2, "scan": 2, "unanswerable": 2,
    }


def test_pilot_selects_a_real_followup_within_the_category_quotas():
    full_set = json.loads((Path(__file__).resolve().parents[1] / "golden.json").read_text(encoding="utf-8"))
    chosen = evaluation.select_pilot(full_set)
    assert chosen == evaluation.select_pilot(list(reversed(full_set)))
    assert Counter(row["category"] for row in chosen) == {
        "text": 4, "table": 2, "scan": 2, "unanswerable": 2,
    }
    assert any(row["history"] for row in chosen)
    outside_sample = next(row for row in full_set
                          if row["category"] == "text" and row not in chosen)
    only_one_followup = [{**row, "history": [{}] if row == outside_sample else []} for row in full_set]
    assert any(row["id"] == outside_sample["id"] for row in evaluation.select_pilot(only_one_followup))


def test_grade_matches_the_exact_source_and_discounts_execution_failure():
    item = {"category": "table", "source": "A.pdf", "page": 1,
            "expected_answer": "70 kg"}
    trace = {"hits": [{"source": "A.pdf", "pages": [1, 2]}]}
    answer = {"answer": "70 kg [p.1].", "found": True,
              "citations": [{"source": "B.pdf", "page": 1}]}
    assert grade(item, answer, trace) == {
        "retrieved": True, "cited": False, "correct": True,
        "abstained": False, "false_rejection": False,
    }
    assert grade({"category": "unanswerable"}, None, trace)["correct"] is False
    assert grade({"category": "unanswerable"}, None, trace)["abstained"] is False


def test_calibration_respects_the_inclusive_gate_and_excludes_failed_rows():
    rows = [
        {"category": "text", "best_score": -3.2, "error": None},
        {"category": "scan", "best_score": -3.7, "error": None},
        {"category": "unanswerable", "best_score": -3.9, "error": None},
        {"category": "unanswerable", "best_score": -2, "error": "TimeoutError"},
    ]
    result = calibrate(rows, -3.6)
    assert -3.9 < result["threshold"] <= -3.7
    assert result["chosen"]["false_rejections"] == 0
    assert result["chosen"]["rejected_unanswerable"] == 1
    measured_only = calibrate(rows, None)
    assert -3.9 < measured_only["threshold"] <= -3.7
    assert all(row["threshold"] != -3.6 for row in measured_only["sweep"])


def test_failure_remains_in_intent_to_evaluate_denominator():
    rows = [
        {"category": "text", "error": "TimeoutError", "latency_s": 1,
         "correct": False, "retrieved": None, "cited": None, "abstained": False,
         "false_rejection": False, "calls": []},
        {"category": "unanswerable", "error": None, "latency_s": 2,
         "correct": True, "retrieved": None, "cited": None, "abstained": True,
         "false_rejection": False, "calls": []},
    ]
    summary = summarize(rows)
    assert summary["correct"] == 1 and summary["failures"] == 1
    assert summary["score"] == 0.5 and summary["p95_s"] == 2
    assert [stage[1:] for stage in STAGES] == [
        ("vector", False, False), ("hybrid", False, False), ("reranked", False, False),
        ("reranked", True, False), ("reranked", True, True),
    ]


def test_gate_abstention_is_graded_but_invalid_model_output_is_an_error(monkeypatch):
    async def retrieve(*args, **kwargs):
        return [Hit({"chunk_id": "x", "source": "A.pdf", "source_pages": [1],
                     "section": "Luggage", "body": "The allowance is 70 kg."},
                    0.25, rerank_score=-4)]

    async def generate(*args, **kwargs):
        return SimpleNamespace(name="gemini", model="test"), "malformed JSON", {}

    monkeypatch.setattr("app.answer.retrieve", retrieve)
    monkeypatch.setattr("eval.measured_route", generate)
    store = SimpleNamespace(manifest={"chunks_sha256": "chunks", "vectors_sha256": "vectors"})
    item = {"id": "unanswerable-01", "category": "unanswerable", "history": [],
            "question": "Test question?", "expected_answer": ABSTAIN, "source": None, "page": None}
    rejected = asyncio.run(evaluate(item, STAGES[-1], -3.6, store, None, [], None))
    invalid = asyncio.run(evaluate(item, STAGES[-2], -3.6, store, None, [], None))
    assert rejected["correct"] is True and rejected["gate_rejected"]
    assert invalid["response"]["found"] is False and invalid["correct"] is False
    assert invalid["error"] == "InvalidGroundedOutput" and not invalid["abstained"]


def test_transport_retries_rate_limits_and_records_each_attempt():
    requests = []

    def handler(request):
        requests.append(request)
        if len(requests) == 1:
            return httpx.Response(429, headers={"Retry-After": "0"})
        return httpx.Response(200, json={"result": {"usage": {"input_tokens": 3, "total_tokens": 3}}})

    async def run():
        events = []
        async with httpx.AsyncClient(base_url="https://example.test/client/v4/accounts/test/",
                                     transport=httpx.MockTransport(handler)) as client:
            response = await MeasuredClient(client, events).post(EMBED_URL, json={"queries": ["query"]})
        return response, events

    result, events = asyncio.run(run())
    assert result.status_code == 200
    assert [event["status"] for event in events] == [429, 200]
    assert events[-1]["provider"] == "cloudflare"
    assert events[-1]["model"] == "@cf/qwen/qwen3-embedding-0.6b"
    assert events[-1]["usage"]["prompt_tokens"] == 3
    assert events[-1]["usage"]["completion_tokens"] is None
    assert evaluation.usage_counts({"result": {"data": [[0.3]]}}) is None


def test_score_floor_fails_the_ten_question_run_and_keeps_evidence(monkeypatch, tmp_path):
    async def failed_case(item, stage, *args, **kwargs):
        assert stage[0] == "improved"
        return {**item, "correct": False, "error": "TimeoutError", "latency_s": 1,
                "retrieved": None, "cited": None, "abstained": False,
                "false_rejection": False, "hits": [], "calls": [], "best_score": None}

    monkeypatch.setattr("eval.evaluate", failed_case)
    monkeypatch.setattr("eval.cloudflare_client_options", lambda: {"base_url": "https://example.test/"})
    args = SimpleNamespace(pilot=False, stage=None, n=10, min_score=0.70,
                           threshold=-3.6, pause=0, calibrate=False, evidence_dir=tmp_path,
                           report=tmp_path / "report.md")
    code = asyncio.run(run(args, select_questions(dataset(), 10), SimpleNamespace(chunks=[{}])))
    assert code == 1
    path, = tmp_path.glob("*/cases.jsonl")
    assert len(path.read_text(encoding="utf-8").splitlines()) == 10
    assert "| improved |" in args.report.read_text(encoding="utf-8")


def test_pricing_uses_only_reported_tokens_for_the_fields_each_model_charges():
    calls = [
        {"model": "@cf/qwen/qwen3-embedding-0.6b", "usage": {"prompt_tokens": 1000}},
        {"model": "@cf/baai/bge-reranker-base", "usage": {"prompt_tokens": 3000}},
        {"model": "@cf/baai/bge-reranker-base", "usage": None},
        {"model": "gemini-3.5-flash-lite", "usage": {"prompt_tokens": 100}},
    ]
    row = {"category": "text", "error": None, "correct": True, "retrieved": True,
           "cited": True, "abstained": False, "false_rejection": False, "latency_s": 1, "calls": calls}
    metrics = summarize([row])
    assert metrics["priced_calls"] == 2
    assert metrics["input_tokens"] == 4100
    assert metrics["output_calls"] == 0
    assert metrics["priced_cost_per_question"] == pytest.approx((1000 * 0.0118 + 3000 * 0.00311) / 1_000_000)


def test_pilot_calibrates_and_retests_the_same_ten_cases(monkeypatch, tmp_path):
    raw_golden = json.loads((Path(__file__).resolve().parents[1] / "golden.json").read_text(encoding="utf-8"))
    questions = evaluation.select_pilot(raw_golden)
    stages_called = []

    async def good_case(item, stage, threshold, store, client, generation, judge):
        stages_called.append((stage[0], item["id"], threshold))
        assert [provider.name for provider in generation] == ["gemini"]
        assert judge.name == "groq"
        assert str(client.base_url) == "https://example.test/client/v4/accounts/test/"
        answerable = item["category"] != "unanswerable"
        response = {"found": answerable}
        return {**item, "error": None, "correct": True,
                "retrieved": True if answerable else None, "cited": True if answerable else None,
                "abstained": not answerable, "false_rejection": False, "latency_s": 1,
                "calls": [], "best_score": 0.8 if answerable else 0.2, "response": response}

    monkeypatch.setattr("eval.evaluate", good_case)
    monkeypatch.setattr("eval.cloudflare_client_options",
                        lambda: {"base_url": "https://example.test/client/v4/accounts/test/"})
    args = SimpleNamespace(pilot=True, stage=None, n=10, min_score=0, threshold=None, pause=0,
                           calibrate=False, evidence_dir=tmp_path, report=tmp_path / "report.md")
    store = SimpleNamespace(chunks=[{}], manifest={"chunks_sha256": "chunk-hash",
                                                   "vectors_sha256": "vector-hash"})
    assert asyncio.run(run(args, questions, store)) == 0
    assert len(stages_called) == 20
    expected_ids = [row["id"] for row in questions]
    assert stages_called[:10] == [("rewritten", row_id, None) for row_id in expected_ids]
    assert [(stage, row_id) for stage, row_id, _ in stages_called[10:]] == [
        ("improved", row_id) for row_id in expected_ids
    ]
    path, = tmp_path.glob("*/calibration.json")
    calibration = json.loads(path.read_text(encoding="utf-8"))
    assert 0.2 < calibration["threshold"] <= 0.8
    assert set(calibration["ids"]) == set(expected_ids)
    assert calibration["vectors_sha256"] == "vector-hash"
    assert calibration["rerank_model"] == "@cf/baai/bge-reranker-base"
    assert "in-sample" in args.report.read_text(encoding="utf-8")


@pytest.mark.parametrize(("metric", "value"), [
    ("retrieved", 6), ("correct", 7), ("abstained", 1), ("invalid_citations", 1),
])
def test_pilot_fails_each_required_quality_check(metric, value):
    metrics = {"retrieved": 7, "correct": 8, "abstained": 2, "invalid_citations": 0}
    assert all(evaluation.pilot_checks(metrics).values())
    metrics[metric] = value
    assert not all(evaluation.pilot_checks(metrics).values())


def test_offline_diagnostic_uses_reviewed_chunks_without_loading_a_vector_store(monkeypatch, tmp_path):
    def fail_if_called():
        pytest.fail("offline BM25 attempted to load the vector index")

    monkeypatch.setattr("app.answer.get_store", fail_if_called)
    monkeypatch.setenv("RAG_MIN_RERANK_SCORE", "unconfigured")
    monkeypatch.setattr("sys.argv", ["eval.py", "--offline", "--n", "10",
                                    "--evidence-dir", str(tmp_path)])
    assert evaluation.main() == 0
    path, = tmp_path.glob("*/cases.jsonl")
    assert len(path.read_text(encoding="utf-8").splitlines()) == 10


def test_gated_cli_requires_measured_threshold_before_loading_index(monkeypatch, capsys):
    def fail_if_called():
        pytest.fail("gated CLI attempted to load the vector index without a threshold")

    monkeypatch.setattr("app.answer.get_store", fail_if_called)
    monkeypatch.setenv("RAG_MIN_RERANK_SCORE", "")
    monkeypatch.setattr("sys.argv", ["eval.py", "--stage", "improved", "--confirm-source-use"])
    with pytest.raises(SystemExit) as exc:
        evaluation.main()
    assert exc.value.code == 2
    assert "Set a measured Cloudflare threshold" in capsys.readouterr().err
