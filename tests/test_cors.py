"""Check the chat API's browser origin policy without provider calls."""

from pathlib import Path
from runpy import run_path

import pytest
from fastapi.testclient import TestClient

from app import config


@pytest.mark.parametrize(
    ("configured", "origin", "allowed"),
    [
        ("  https://llm-service.vercel.app  ", "https://llm-service.vercel.app", True),
        ("https://llm-service.vercel.app", "https://llm-service-preview.vercel.app", False),
        ("https://llm-service.vercel.app", "http://127.0.0.1:5173", False),
        ("http://127.0.0.1:5173, http://localhost:5173", "http://localhost:5173", True),
        (None, "http://localhost:5173", False),
    ],
)
def test_chat_cors_preflight(monkeypatch, configured, origin, allowed):
    if configured is None:
        monkeypatch.setenv("CORS_ALLOWED_ORIGINS", "")
    else:
        monkeypatch.setenv("CORS_ALLOWED_ORIGINS", configured)

    settings = run_path(config.__file__)
    monkeypatch.setattr(config, "CORS_ALLOWED_ORIGINS", settings["CORS_ALLOWED_ORIGINS"])
    app = run_path(str(Path(config.__file__).resolve().parents[1] / "main.py"))["app"]

    with TestClient(app) as client:
        response = client.options(
            "/chat",
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "Content-Type",
            },
        )
        health = client.get("/health", headers={"Origin": origin})

    assert health.status_code == 200
    assert health.headers.get("access-control-allow-origin") == (origin if allowed else None)
    assert response.headers.get("access-control-allow-origin") == (origin if allowed else None)
    assert "access-control-allow-credentials" not in response.headers
    if allowed:
        assert response.status_code == 200
        assert response.headers["access-control-allow-methods"] == "GET, POST"
        assert "content-type" in response.headers["access-control-allow-headers"].lower()


def test_cors_rejects_wildcard_configuration(monkeypatch):
    monkeypatch.setenv("CORS_ALLOWED_ORIGINS", "https://llm-service.vercel.app, *")
    with pytest.raises(ValueError, match="exact origins"):
        run_path(config.__file__)
