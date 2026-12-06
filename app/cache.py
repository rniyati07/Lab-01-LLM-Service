
"""Bounded, time-limited response cache for the chat service."""

import hashlib
import json
from dataclasses import dataclass

from cachetools import TTLCache

from app.config import (
    CACHE_MAX_SIZE,
    CACHE_TTL_SECONDS,
    CHAT_MAX_TOKENS,
    PROVIDERS,
)


# ============================================================
# Cached Response Structure
# ============================================================

@dataclass(frozen=True)
class CachedResponse:
    """A successfully completed chat response."""

    text: str
    provider: str
    model: str


# ============================================================
# Response Cache
# ============================================================

class ResponseCache:
    """Bounded in-memory cache with automatic expiration."""

    def __init__(
        self,
        max_size: int = CACHE_MAX_SIZE,
        ttl_seconds: int = CACHE_TTL_SECONDS,
    ):
        self._cache = TTLCache(
            maxsize=max_size,
            ttl=ttl_seconds,
        )

    @staticmethod
    def make_key(messages: list[dict]) -> str:
        """Generate a deterministic key from request configuration."""

        payload = {
            "version": "m1-v1",
            "messages": messages,
            "max_tokens": CHAT_MAX_TOKENS,
            "providers": [
                {
                    "name": provider.name,
                    "model": provider.model,
                }
                for provider in PROVIDERS
            ],
        }

        serialized = json.dumps(
            payload,
            sort_keys=True,
            ensure_ascii=False,
            separators=(",", ":"),
        )

        return hashlib.sha256(
            serialized.encode("utf-8")
        ).hexdigest()

    def get(self, key: str) -> CachedResponse | None:
        """Retrieve an existing, unexpired response."""

        return self._cache.get(key)

    def set(
        self,
        key: str,
        response: CachedResponse,
    ) -> None:
        """Store a completed response."""

        if not response.text.strip():
            return

        self._cache[key] = response

    def clear(self) -> None:
        """Remove all cached responses."""

        self._cache.clear()

    def size(self) -> int:
        """Return the number of currently valid entries."""

        return len(self._cache)


# Shared application-level cache.
response_cache = ResponseCache()
