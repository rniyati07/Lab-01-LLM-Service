
"""Lightweight request-rate and concurrency protection."""

import math
import time
from collections import deque

from fastapi import HTTPException

from app.config import MAX_CONCURRENT_REQUESTS


class RequestGuard:
    """Process-local protection for the LLM service."""

    def __init__(
        self,
        max_concurrent: int = MAX_CONCURRENT_REQUESTS,
        requests_per_minute: int = 30,
    ):
        self.max_concurrent = max_concurrent
        self.requests_per_minute = requests_per_minute
        self._active = 0
        self._timestamps = deque()

    def check_rate(self) -> None:
        """Enforce a rolling one-minute request limit."""

        now = time.monotonic()

        while (
            self._timestamps
            and now - self._timestamps[0] >= 60
        ):
            self._timestamps.popleft()

        if len(self._timestamps) >= self.requests_per_minute:
            retry_after = max(
                1,
                math.ceil(
                    60 - (now - self._timestamps[0])
                ),
            )

            raise HTTPException(
                status_code=429,
                detail="Request-rate limit reached.",
                headers={
                    "Retry-After": str(retry_after)
                },
            )

        self._timestamps.append(now)

    def acquire(self) -> None:
        """Reserve an upstream request slot."""

        if self._active >= self.max_concurrent:
            raise HTTPException(
                status_code=429,
                detail="Service is busy. Please try again.",
                headers={"Retry-After": "1"},
            )

        self._active += 1

    def release(self) -> None:
        """Release a previously reserved request slot."""

        if self._active > 0:
            self._active -= 1

    @property
    def active(self) -> int:
        """Return the current active upstream request count."""

        return self._active


request_guard = RequestGuard()
