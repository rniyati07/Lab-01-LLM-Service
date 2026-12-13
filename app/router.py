
"""Ordered provider fallback and response validation."""

import asyncio
import logging
from contextlib import AsyncExitStack
from typing import AsyncIterator

from app.config import (
    PROVIDERS,
    ProviderConfig,
    FIRST_TOKEN_TIMEOUT_SECONDS,
    PROVIDER_TIMEOUT_SECONDS,
    REQUEST_TIMEOUT_SECONDS,
    CHAT_MAX_TOKENS,
    EXTRACT_MAX_TOKENS,
)
from app.providers import complete, stream_completion
from app.schemas import ExtractedData


logger = logging.getLogger("llm_service.router")


# ============================================================
# Router Exceptions
# ============================================================

class ProvidersUnavailable(Exception):
    """All eligible LLM providers failed."""


class StreamInterrupted(Exception):
    """A provider failed after answer streaming began."""


class ProviderRefusal(Exception):
    """A provider returned an explicit refusal."""


# ============================================================
# Failure Logging
# ============================================================

def log_failure(
    endpoint: str,
    provider: ProviderConfig,
    exc: Exception,
) -> None:
    """Record provider failures without exposing sensitive data."""

    logger.warning(
        "endpoint=%s provider=%s status=failed "
        "error=%s http_status=%s",
        endpoint,
        provider.name,
        type(exc).__name__,
        getattr(exc, "status_code", None),
    )


# ============================================================
# Streaming Chat Fallback
# ============================================================

async def route_chat(
    messages: list[dict],
) -> AsyncIterator[tuple[ProviderConfig, str]]:
    """Stream answer chunks using ordered provider fallback."""

    loop = asyncio.get_running_loop()
    overall_deadline = loop.time() + REQUEST_TIMEOUT_SECONDS

    for provider in PROVIDERS:

        if loop.time() >= overall_deadline:
            break

        attempt_start = loop.time()

        attempt_deadline = min(
            attempt_start + PROVIDER_TIMEOUT_SECONDS,
            overall_deadline,
        )

        first_token_deadline = min(
            attempt_start + FIRST_TOKEN_TIMEOUT_SECONDS,
            attempt_deadline,
        )

        emitted = False
        finish_reason = None

        logger.info(
            "endpoint=/chat provider=%s status=attempting",
            provider.name,
        )

        try:
            async with AsyncExitStack() as stack:

                # Include connection establishment in TTFT deadline.
                async with asyncio.timeout_at(first_token_deadline):
                    stream = await stack.enter_async_context(
                        stream_completion(
                            provider=provider,
                            messages=messages,
                            max_tokens=CHAT_MAX_TOKENS,
                        )
                    )

                iterator = stream.__aiter__()

                while True:

                    deadline = (
                        attempt_deadline
                        if emitted
                        else first_token_deadline
                    )

                    try:
                        async with asyncio.timeout_at(deadline):
                            chunk = await anext(iterator)

                    except StopAsyncIteration:
                        break

                    if not chunk.choices:
                        continue

                    choice = chunk.choices[0]

                    if choice.finish_reason:
                        finish_reason = choice.finish_reason

                    if (
                        finish_reason == "content_filter"
                        or getattr(choice.delta, "refusal", None)
                    ):
                        raise ProviderRefusal(
                            "Provider declined the request."
                        )

                    content = choice.delta.content

                    if not content:
                        continue

                    emitted = True

                    yield provider, content

                if not emitted:
                    raise ValueError("Empty model response.")

                if finish_reason != "stop":
                    raise ValueError("Incomplete model response.")

            logger.info(
                "endpoint=/chat provider=%s status=success",
                provider.name,
            )

            return

        except asyncio.CancelledError:
            raise

        except ProviderRefusal:
            logger.info(
                "endpoint=/chat provider=%s status=refused",
                provider.name,
            )
            raise

        except Exception as exc:

            log_failure("/chat", provider, exc)

            # Do not mix answers from different providers.
            if emitted:
                raise StreamInterrupted(
                    "Model response was interrupted."
                ) from None

            # No answer text emitted: fallback is safe.
            logger.info(
                "endpoint=/chat provider=%s status=fallback",
                provider.name,
            )

    raise ProvidersUnavailable(
        "All LLM providers are currently unavailable."
    )


# ============================================================
# Structured Extraction Fallback
# ============================================================

async def route_extraction(
    messages: list[dict],
    response_format: dict,
) -> tuple[ProviderConfig, ExtractedData]:
    """Return the first valid structured provider response."""

    loop = asyncio.get_running_loop()
    overall_deadline = loop.time() + REQUEST_TIMEOUT_SECONDS

    for provider in PROVIDERS:

        if loop.time() >= overall_deadline:
            break

        deadline = min(
            loop.time() + PROVIDER_TIMEOUT_SECONDS,
            overall_deadline,
        )

        logger.info(
            "endpoint=/extract provider=%s status=attempting",
            provider.name,
        )

        try:
            async with asyncio.timeout_at(deadline):

                response = await complete(
                    provider=provider,
                    messages=messages,
                    max_tokens=EXTRACT_MAX_TOKENS,
                    response_format=response_format,
                )

                if not response.choices:
                    raise ValueError("Model returned no choices.")

                choice = response.choices[0]

                if (
                    choice.finish_reason == "content_filter"
                    or getattr(choice.message, "refusal", None)
                ):
                    raise ProviderRefusal(
                        "Provider declined the request."
                    )

                content = choice.message.content

                if not content or choice.finish_reason != "stop":
                    raise ValueError(
                        "Empty or incomplete extraction response."
                    )

                extracted = ExtractedData.model_validate_json(
                    content
                )

            logger.info(
                "endpoint=/extract provider=%s status=success",
                provider.name,
            )

            return provider, extracted

        except asyncio.CancelledError:
            raise

        except ProviderRefusal:
            logger.info(
                "endpoint=/extract provider=%s status=refused",
                provider.name,
            )
            raise

        except Exception as exc:

            log_failure("/extract", provider, exc)

            logger.info(
                "endpoint=/extract provider=%s status=fallback",
                provider.name,
            )

    raise ProvidersUnavailable(
        "No provider returned a valid structured response."
    )


async def route_text(messages, *, max_tokens=CHAT_MAX_TOKENS, providers=None, attempts=None):
    """Non-streaming text completion through the existing fallback router."""
    loop = asyncio.get_running_loop()
    overall = loop.time() + REQUEST_TIMEOUT_SECONDS
    for provider in (PROVIDERS if providers is None else providers):
        if loop.time() >= overall:
            break
        try:
            async with asyncio.timeout_at(min(overall, loop.time() + PROVIDER_TIMEOUT_SECONDS)):
                response = await complete(provider=provider, messages=messages, max_tokens=max_tokens)
                if not response.choices:
                    raise ValueError("No completion choices")
                choice = response.choices[0]
                if choice.finish_reason == "content_filter" or getattr(choice.message, "refusal", None):
                    raise ProviderRefusal("Provider declined the request.")
                content = choice.message.content
                if choice.finish_reason != "stop" or not isinstance(content, str) or not content.strip():
                    raise ValueError("Empty or incomplete completion")
                usage = getattr(response, "usage", None)
                counts = {k: getattr(usage, k, None) for k in ("prompt_tokens", "completion_tokens", "total_tokens")}
                return provider, content.strip(), counts
        except (asyncio.CancelledError, ProviderRefusal):
            raise
        except Exception as exc:
            if attempts is not None:
                headers = getattr(getattr(exc, "response", None), "headers", {})
                attempts.append({
                    "provider": provider.name,
                    "model": provider.model,
                    "error": type(exc).__name__,
                    "status": getattr(exc, "status_code", None),
                    "retry_after": headers.get("retry-after"),
                })
            log_failure("/answer", provider, exc)
    raise ProvidersUnavailable("No provider returned a complete answer.")

