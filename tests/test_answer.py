"""Offline tests for grounded answers, gating, rewriting and the HTTP contract."""
import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

import app.answer as a
from app.cache import ResponseCache
from app.retrieval import Hit


def hit(source="A.pdf", pages=(1,), score=0.8, body="The allowance is 70 kg."):
    return Hit({"chunk_id": source, "source": source, "source_pages": list(pages),
                "section": "Allowance", "body": body}, 0.6, rerank_score=score)


def output(answer="The allowance is 70 kg [p.1].", claims=None):
    if claims is None:
        claims = [{"chunk": 1, "page": 1, "quote": "The allowance is 70 kg."}]
    return json.dumps({"answer": answer, "citations": claims})


def provider():
    return SimpleNamespace(name="gemini", model="test-model")


@pytest.mark.parametrize("bad", [{"question": " "}, {"question": "x", "history": [{"role": "system", "content": "x"}]}, {"question": "x", "extra": 1}])
def test_invalid_request(bad):
    with pytest.raises(ValidationError):
        a.AnswerRequest.model_validate(bad)


def test_valid_citation():
    result = a.grounded_response(output(), [hit()])
    assert result.found and result.citations[0].source == "A.pdf"


@pytest.mark.parametrize("raw", ["not json", output("Invented [p.999]."),
    output(claims=[{"chunk": 2, "page": 1, "quote": "The allowance is 70 kg."}]),
    output(claims=[{"chunk": 1, "page": 999, "quote": "The allowance is 70 kg."}]),
    output(claims=[{"chunk": 1, "page": 1, "quote": "Invented fare."}]),
    output("Uncited claim", []), output(a.ABSTAIN, [])])
def test_invalid_grounding(raw):
    assert a.grounded_response(raw, [hit()]) == a.abstention()


def test_same_page_different_sources():
    result = a.grounded_response(output(claims=[{"chunk": 2, "page": 1, "quote": "The allowance is 70 kg."}]), [hit(), hit("B.pdf")])
    assert result.citations[0].source == "B.pdf"


def test_joined_page_citation():
    claims = [{"chunk": 1, "page": i, "quote": "The allowance is 70 kg."} for i in (1, 2)]
    assert a.grounded_response(output("70 kg [p.1] [p.2].", claims), [hit(pages=(1, 2))]).found
    assert not a.grounded_response(output(), [hit(pages=(1, 2))]).found


@pytest.fixture
def setup(monkeypatch):
    store = SimpleNamespace(manifest={"chunks_sha256": "test", "vectors_sha256": "test-vectors"})
    route = AsyncMock(return_value=(provider(), output(), {"total_tokens": 12}))
    retrieval = AsyncMock(return_value=[hit()])
    monkeypatch.setattr(a, "retrieve", retrieval)
    return store, route, retrieval, ResponseCache(max_size=8, ttl_seconds=60)


def test_gate_skips_answer_model(setup):
    store, route, retrieval, cache = setup
    retrieval.return_value = [hit(score=0.3)]
    trace = {}
    result = asyncio.run(a.answer_question(a.AnswerRequest(question="Canada?"), store, None, route_text=route, cache=cache, trace=trace, threshold=0.4))
    assert result == a.abstention() and trace["gate_rejected"]
    route.assert_not_awaited()


def test_followup_rewrite_and_cache(setup):
    store, route, retrieval, cache = setup
    route.side_effect = [(provider(), "What is the luggage allowance?", {}), (provider(), output(), {})]
    request = a.AnswerRequest(question="How much?", history=[{"role": "user", "content": "Luggage"}])
    result = asyncio.run(a.answer_question(request, store, None, route_text=route, cache=cache, threshold=0.4))
    assert result.found
    assert retrieval.await_args.args[2] == "What is the luggage allowance?"
    second = asyncio.run(a.answer_question(a.AnswerRequest(question="What is the luggage allowance?"), store, None, route_text=route, cache=cache, threshold=0.4))
    assert result == second and route.await_count == 2 and retrieval.await_count == 1


def test_baseline_without_gate(setup):
    store, route, retrieval, cache = setup
    retrieval.return_value = [hit(score=None)]
    result = asyncio.run(a.answer_question(a.AnswerRequest(question="Allowance?"), store, None, route_text=route, mode="vector", gate=False, rewrite=False))
    assert result.found and retrieval.await_args.kwargs["mode"] == "vector"


def test_threshold_cache_isolation(setup):
    store, route, retrieval, cache = setup
    q = a.AnswerRequest(question="Allowance?")
    assert asyncio.run(a.answer_question(q, store, None, route_text=route, cache=cache, threshold=0.4)).found
    assert not asyncio.run(a.answer_question(q, store, None, route_text=route, cache=cache, threshold=0.9)).found
    assert retrieval.await_count == 2


def test_bad_output_not_cached(setup):
    store, route, retrieval, cache = setup
    route.return_value = (provider(), "malformed", {})
    result = asyncio.run(a.answer_question(a.AnswerRequest(question="Allowance?"), store, None, route_text=route, cache=cache, threshold=0.4))
    assert not result.found and cache.size() == 0


def test_endpoint_schema_and_error(setup, monkeypatch):
    from app import router, limits, cache
    store, route, retrieval, local_cache = setup
    monkeypatch.setattr(a, "get_store", lambda: store)
    monkeypatch.setattr(router, "route_text", route)
    monkeypatch.setattr(limits, "request_guard", limits.RequestGuard())
    monkeypatch.setattr(cache, "response_cache", local_cache)
    monkeypatch.setenv("RAG_MIN_RERANK_SCORE", "0.4")
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "0" * 32)
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "test-token")
    retrieval.return_value = [hit(score=0.8)]
    app = FastAPI()
    app.include_router(a.api)
    with TestClient(app) as c:
        res = c.post("/answer", json={"question": "Allowance?", "history": []})
        assert res.status_code == 200
        assert set(res.json()) == {"answer", "found", "citations"}
        assert res.json()["found"]
        assert [p.name for p in route.await_args.kwargs["providers"]] == ["gemini"]
        retrieval.side_effect = RuntimeError("upstream failure")
        res = c.post("/answer", json={"question": "Different question"})
        assert res.status_code == 503
        assert limits.request_guard.active == 0
        retrieval.side_effect = a.RerankingQueryTooLong()
        assert c.post("/answer", json={"question": "A long question"}).status_code == 422
        assert c.post("/answer", json={"question": " "}).status_code == 422


def test_uncalibrated_gate_rejects_configuration_without_retrieving(setup):
    store, route, retrieval, _ = setup
    with pytest.raises(ValueError, match="calibrated"):
        asyncio.run(a.answer_question(a.AnswerRequest(question="Allowance?"),
                                      store, None, route_text=route))
    route.assert_not_awaited()
    retrieval.assert_not_awaited()


def test_router_fallback_and_usage(monkeypatch):
    from app import router
    reply = SimpleNamespace(choices=[SimpleNamespace(finish_reason="stop", message=SimpleNamespace(content="answer", refusal=None))], usage=SimpleNamespace(prompt_tokens=5, completion_tokens=2, total_tokens=7))
    mocked = AsyncMock(side_effect=[TimeoutError(), reply])
    monkeypatch.setattr(router, "complete", mocked)
    p, text, usage = asyncio.run(router.route_text([{"role": "user", "content": "x"}]))
    assert p.name == router.PROVIDERS[1].name and text == "answer" and usage["total_tokens"] == 7


@pytest.mark.parametrize("raw", [
    "```json\n" + output() + "\n```",
    output("The allowance is 70 kg [p. 1]."),
    "```JSON\n" + output("The allowance is 70 kg [p. 1].") + "\n```",
])
def test_accept_valid_format_variations(raw):
    result = a.grounded_response(raw, [hit()])
    assert result.found
    assert result.answer == "The allowance is 70 kg [p.1]."


def test_reject_fenced_fabricated_quote():
    raw = "```json\n" + output(claims=[{"chunk": 1, "page": 1, "quote": "Invented evidence."}]) + "\n```"
    assert a.grounded_response(raw, [hit()]) == a.abstention()


def test_reject_fence_with_extra_prose():
    raw = "Here is the answer:\n```json\n" + output() + "\n```"
    assert a.grounded_response(raw, [hit()]) == a.abstention()
