
"""Asynchronous integrations for supported LLM providers."""

from contextlib import asynccontextmanager

import httpx2
from openai import AsyncOpenAI

from app.config import (
    ProviderConfig,
    CONNECT_TIMEOUT_SECONDS,
    PROVIDER_TIMEOUT_SECONDS,
    CHAT_MAX_TOKENS,
)


def create_client(provider: ProviderConfig) -> AsyncOpenAI:
    """Create an asynchronous client for the selected provider."""

    return AsyncOpenAI(
        api_key=provider.api_key,
        base_url=provider.base_url,
        timeout=httpx2.Timeout(
            timeout=PROVIDER_TIMEOUT_SECONDS,
            connect=CONNECT_TIMEOUT_SECONDS,
        ),
        max_retries=0,
    )


def build_request_options(
    provider: ProviderConfig,
    max_tokens: int,
) -> dict:
    """Build provider-specific generation parameters."""

    options = {
        "model": provider.model,
        "temperature": 0.2,
    }

    if provider.name == "groq":
        options["max_completion_tokens"] = max_tokens
        options["reasoning_effort"] = "low"

    elif provider.name == "nvidia":
        options["max_tokens"] = max_tokens
        options["extra_body"] = {
            "chat_template_kwargs": {
                "enable_thinking": False,
            }
        }

    elif provider.name == "gemini":
        options["max_tokens"] = max_tokens
        options["reasoning_effort"] = "low"

    else:
        raise ValueError(
            f"Unsupported provider: {provider.name}"
        )

    return options


async def complete(
    provider: ProviderConfig,
    messages: list[dict],
    max_tokens: int = CHAT_MAX_TOKENS,
    response_format: dict | None = None,
):
    """Request a complete, non-streaming LLM response."""

    options = build_request_options(provider, max_tokens)

    if response_format is not None:
        options["response_format"] = response_format

    async with create_client(provider) as client:
        response = await client.chat.completions.create(
            messages=messages,
            stream=False,
            **options,
        )

        return response


@asynccontextmanager
async def stream_completion(
    provider: ProviderConfig,
    messages: list[dict],
    max_tokens: int = CHAT_MAX_TOKENS,
):
    """Open a genuine streaming LLM response."""

    options = build_request_options(provider, max_tokens)

    async with create_client(provider) as client:
        stream = await client.chat.completions.create(
            messages=messages,
            stream=True,
            **options,
        )

        async with stream:
            yield stream
