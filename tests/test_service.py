
"""Automated functional and reliability tests."""

import asyncio
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

import main
import app.router as router

from app.cache import response_cache
from app.limits import RequestGuard
from app.schemas import ChatRequest


# ============================================================
# Test Helpers
# ============================================================

def make_chunk(text=None, finish=None, refusal=None):
    return SimpleNamespace(
        choices=[
            SimpleNamespace(
                delta=SimpleNamespace(
                    content=text,
                    refusal=refusal,
                ),
                finish_reason=finish,
            )
        ]
    )


def make_completion(content):
    return SimpleNamespace(
        choices=[
            SimpleNamespace(
                finish_reason="stop",
                message=SimpleNamespace(
                    content=content,
                    refusal=None,
                ),
            )
        ]
    )


def parse_events(response):
    """Convert SSE response text into structured events."""

    events = []

    for block in response.text.strip().split("\n\n"):
        event = None
        data = None

        for line in block.splitlines():
            if line.startswith("event:"):
                event = line[6:].strip()

            elif line.startswith("data:"):
                data = json.loads(line[5:].strip())

        if event is not None and data is not None:
            events.append((event, data))

    return events


def successful_stream(calls, failed=()):
    """Build a deterministic mocked streaming provider."""

    @asynccontextmanager
    async def mock_stream(provider, **kwargs):
        calls.append(provider.name)

        if provider.name in failed:
            raise TimeoutError("Simulated timeout")

        async def chunks():
            yield make_chunk("Artificial intelligence")
            yield make_chunk(" learns from data.")
            yield make_chunk(finish="stop")

        yield chunks()

    return mock_stream


@pytest.fixture(autouse=True)
def reset_state(monkeypatch):
    """Isolate cache and request limits between tests."""

    response_cache.clear()

    monkeypatch.setattr(
        main,
        "request_guard",
        RequestGuard(
            max_concurrent=2,
            requests_per_minute=30,
        ),
    )

    # Prevent accidental real provider calls.
    monkeypatch.setattr(
        router,
        "stream_completion",
        successful_stream(
            [],
            failed=("gemini", "groq", "nvidia"),
        ),
    )

    monkeypatch.setattr(
        router,
        "complete",
        AsyncMock(side_effect=TimeoutError),
    )

    yield

    response_cache.clear()


@pytest.fixture
def client():
    with TestClient(main.app) as test_client:
        yield test_client


# ============================================================
# API and Input Validation
# ============================================================

def test_health_endpoint(client):
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json()["status"] == "healthy"


@pytest.mark.parametrize(
    "endpoint,payload",
    [
        ("/chat", {"message": ""}),
        ("/chat", {"message": "   "}),
        ("/extract", {"text": ""}),
    ],
)
def test_invalid_requests(client, endpoint, payload):
    response = client.post(endpoint, json=payload)

    assert response.status_code == 422


# ============================================================
# Streaming and Caching
# ============================================================

def test_chat_stream_and_cache(client, monkeypatch):
    calls = []

    monkeypatch.setattr(
        router,
        "stream_completion",
        successful_stream(calls),
    )

    payload = {"message": "What is AI?"}

    first = client.post("/chat", json=payload)
    second = client.post("/chat", json=payload)

    assert first.status_code == 200
    assert second.status_code == 200

    first_events = parse_events(first)
    second_events = parse_events(second)

    assert first_events[0][1]["cache_hit"] is False
    assert second_events[0][1]["cache_hit"] is True

    first_text = "".join(
        data["text"]
        for event, data in first_events
        if event == "token"
    )

    second_text = "".join(
        data["text"]
        for event, data in second_events
        if event == "token"
    )

    assert first_text == second_text

    # Only one upstream call for two identical requests.
    assert calls == ["gemini"]

    assert first_events[-1][0] == "done"
    assert second_events[-1][0] == "done"

    assert response_cache.size() == 1
    assert main.request_guard.active == 0


# ============================================================
# Ordered Fallback
# ============================================================

@pytest.mark.parametrize(
    "failed,expected_provider,expected_calls",
    [
        (
            ("gemini",),
            "groq",
            ["gemini", "groq"],
        ),
        (
            ("gemini", "groq"),
            "nvidia",
            ["gemini", "groq", "nvidia"],
        ),
    ],
)
def test_ordered_chat_fallback(
    client,
    monkeypatch,
    failed,
    expected_provider,
    expected_calls,
):
    calls = []

    monkeypatch.setattr(
        router,
        "stream_completion",
        successful_stream(calls, failed),
    )

    response = client.post(
        "/chat",
        json={"message": "Test fallback"},
    )

    assert response.status_code == 200

    events = parse_events(response)

    assert events[0][1]["provider"] == expected_provider
    assert events[-1][0] == "done"

    assert calls == expected_calls
    assert main.request_guard.active == 0


def test_all_chat_providers_fail(client, monkeypatch):
    calls = []

    monkeypatch.setattr(
        router,
        "stream_completion",
        successful_stream(
            calls,
            failed=("gemini", "groq", "nvidia"),
        ),
    )

    response = client.post(
        "/chat",
        json={"message": "Test outage"},
    )

    assert response.status_code == 503
    assert calls == ["gemini", "groq", "nvidia"]
    assert response_cache.size() == 0
    assert main.request_guard.active == 0


# ============================================================
# Interrupted Streams and Refusals
# ============================================================

@pytest.mark.parametrize("partial_text", [None, "Partial essay"])
def test_chat_length_limit(client, monkeypatch, partial_text):
    calls = []

    @asynccontextmanager
    async def provider_stream(provider, **kwargs):
        calls.append(provider.name)

        async def chunks():
            if provider.name == "gemini":
                yield make_chunk(text=partial_text, finish="length")
            else:
                yield make_chunk("Complete fallback essay", finish="stop")

        yield chunks()

    monkeypatch.setattr(router, "stream_completion", provider_stream)

    response = client.post(
        "/chat", json={"message": "Write a 2,000-word essay on Chennai traffic."}
    )

    assert response.status_code == 200
    events = parse_events(response)
    text_chunks = [data["text"] for event, data in events if event == "token"]
    if partial_text is None:
        assert calls == ["gemini", "groq"]
        assert events[0][1]["provider"] == "groq"
        assert text_chunks == ["Complete fallback essay"]
        assert events[-1][0] == "done"
        assert response_cache.size() == 1
    else:
        assert calls == ["gemini"]
        assert text_chunks == [partial_text]
        assert events[-1][0] == "error"
        assert events[-1][1]["code"] == "stream_interrupted"
        assert all(event != "done" for event, _ in events)
        assert response_cache.size() == 0
    assert main.request_guard.active == 0


def test_midstream_failure(client, monkeypatch):
    calls = []

    @asynccontextmanager
    async def broken_stream(provider, **kwargs):
        calls.append(provider.name)

        async def chunks():
            yield make_chunk("Partial answer")
            raise TimeoutError("Simulated stream interruption")

        yield chunks()

    monkeypatch.setattr(
        router,
        "stream_completion",
        broken_stream,
    )

    response = client.post(
        "/chat",
        json={"message": "Test interrupted stream"},
    )

    events = parse_events(response)

    assert response.status_code == 200
    assert events[-1][0] == "error"
    assert events[-1][1]["code"] == "stream_interrupted"

    # No unsafe fallback after answer streaming starts.
    assert calls == ["gemini"]

    assert response_cache.size() == 0
    assert main.request_guard.active == 0


def test_provider_refusal(client, monkeypatch):
    calls = []

    @asynccontextmanager
    async def refusal_stream(provider, **kwargs):
        calls.append(provider.name)

        async def chunks():
            yield make_chunk(finish="content_filter")

        yield chunks()

    monkeypatch.setattr(
        router,
        "stream_completion",
        refusal_stream,
    )

    response = client.post(
        "/chat",
        json={"message": "Test explicit refusal"},
    )

    assert response.status_code == 400

    # Explicit provider refusal must not trigger fallback.
    assert calls == ["gemini"]
    assert response_cache.size() == 0
    assert main.request_guard.active == 0


def test_first_token_timeout(client, monkeypatch):
    calls = []

    monkeypatch.setattr(
        router,
        "FIRST_TOKEN_TIMEOUT_SECONDS",
        0.05,
    )

    @asynccontextmanager
    async def slow_stream(provider, **kwargs):
        calls.append(provider.name)

        async def chunks():
            if provider.name == "gemini":
                await asyncio.sleep(0.2)

            yield make_chunk("Valid answer")
            yield make_chunk(finish="stop")

        yield chunks()

    monkeypatch.setattr(
        router,
        "stream_completion",
        slow_stream,
    )

    response = client.post(
        "/chat",
        json={"message": "Test timeout"},
    )

    events = parse_events(response)

    assert response.status_code == 200
    assert events[0][1]["provider"] == "groq"
    assert calls == ["gemini", "groq"]
    assert main.request_guard.active == 0


# ============================================================
# Structured Extraction
# ============================================================

@pytest.mark.parametrize(
    ("provider_date", "expected_date"),
    [
        ("30 February 2026", None),
        ("29 February 2026", None),
        ("31 April 2026", None),
        ("29 February 2024", "29 February 2024"),
        ("28 February 2026", "28 February 2026"),
        ("Yesterday", "Yesterday"),
        ("Last week", "Last week"),
        ("07/08/26", "07/08/26"),
        ("Diwali", "Diwali"),
        (None, None),
        ("February 30, 2026", None),
        ("29 Feb. 2024", "29 Feb. 2024"),
        ("2026-02-30", None),
        ("2024-02-29", "2024-02-29"),
    ],
)
def test_extraction_calendar_date(client, monkeypatch, provider_date, expected_date):
    payment = {"name": "Rahul", "amount": 500.0, "date": provider_date}
    complete = AsyncMock(return_value=make_completion(json.dumps(payment)))
    monkeypatch.setattr(router, "complete", complete)
    text = "Rahul paid 500 rupees"
    if provider_date is not None:
        text += f" on {provider_date}"

    response = client.post("/extract", json={"text": text + "."})

    assert response.status_code == 200
    assert response.json()["data"] == {**payment, "date": expected_date}
    assert response.json()["meta"]["provider"] == "gemini"
    complete.assert_awaited_once()


def test_extraction_fallback(client, monkeypatch):
    invalid = make_completion(
        '{"name":"Rahul","amount":"invalid","date":null}'
    )

    valid = make_completion(
        '{"name":"Rahul","amount":500,"date":"3 Dec"}'
    )

    mock = AsyncMock(side_effect=[invalid, valid])

    monkeypatch.setattr(router, "complete", mock)

    response = client.post(
        "/extract",
        json={
            "text": "Rahul paid 500 rupees on 3 Dec."
        },
    )

    assert response.status_code == 200

    result = response.json()

    assert result["data"]["name"] == "Rahul"
    assert result["data"]["amount"] == 500
    assert result["data"]["date"] == "3 Dec"
    assert result["meta"]["provider"] == "groq"

    attempts = [
        call.kwargs["provider"].name
        for call in mock.await_args_list
    ]

    assert attempts == ["gemini", "groq"]
    assert main.request_guard.active == 0


def test_all_extraction_providers_fail(client):
    response = client.post(
        "/extract",
        json={"text": "Test unavailable providers"},
    )

    assert response.status_code == 503
    assert router.complete.await_count == 3
    assert main.request_guard.active == 0


# ============================================================
# Request Protection
# ============================================================

def test_concurrency_limit(client):
    main.request_guard.acquire()
    main.request_guard.acquire()

    try:
        response = client.post(
            "/chat",
            json={"message": "Test busy service"},
        )

        assert response.status_code == 429
        assert "retry-after" in response.headers

        # Health checks remain available.
        assert client.get("/health").status_code == 200

    finally:
        main.request_guard.release()
        main.request_guard.release()


def test_rate_limit(client, monkeypatch):
    monkeypatch.setattr(
        main,
        "request_guard",
        RequestGuard(
            max_concurrent=2,
            requests_per_minute=1,
        ),
    )

    monkeypatch.setattr(
        router,
        "stream_completion",
        successful_stream([]),
    )

    first = client.post(
        "/chat",
        json={"message": "First request"},
    )

    second = client.post(
        "/chat",
        json={"message": "Second request"},
    )

    assert first.status_code == 200
    assert second.status_code == 429
    assert "retry-after" in second.headers


# ============================================================
# Streaming Cleanup
# ============================================================

@pytest.mark.asyncio
async def test_stream_cancellation_cleanup(monkeypatch):
    closed = []

    @asynccontextmanager
    async def mock_stream(provider, **kwargs):
        async def chunks():
            yield make_chunk("Partial answer")
            yield make_chunk("Remaining answer")
            yield make_chunk(finish="stop")

        try:
            yield chunks()
        finally:
            closed.append(provider.name)

    monkeypatch.setattr(
        router,
        "stream_completion",
        mock_stream,
    )

    async def simulate_cancellation(
        self, scope, receive, send
    ):
        # Consume metadata and the first answer chunk.
        await anext(self.body_iterator)
        await anext(self.body_iterator)

        raise asyncio.CancelledError()

    monkeypatch.setattr(
        main.StreamingResponse,
        "__call__",
        simulate_cancellation,
    )

    response = await main.chat(
        ChatRequest(message="Test cancellation")
    )

    try:
        with pytest.raises(asyncio.CancelledError):
            await response({}, None, None)

    finally:
        await response.body_iterator.aclose()

    assert closed == ["gemini"]
    assert main.request_guard.active == 0
    assert response_cache.size() == 0
