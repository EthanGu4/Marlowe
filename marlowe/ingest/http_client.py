"""A polite JSON client shared by the venue adapters.

Every request waits its turn under a per-venue rate limit, and transient failures (HTTP 429,
5xx, timeouts, dropped connections) are retried with capped exponential backoff and full
jitter, so many workers backing off at once do not retry in lockstep.
"""

import asyncio
import logging
import random
import time
from collections.abc import Awaitable, Callable
from types import TracebackType
from typing import Any, Self

import httpx

logger = logging.getLogger(__name__)

RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})

Sleep = Callable[[float], Awaitable[None]]


class ApiError(RuntimeError):
    """A request that failed for good: a non-retryable status, or retries used up."""


class RateLimiter:
    """Spaces requests at least ``1 / requests_per_second`` apart, across concurrent tasks."""

    def __init__(self, requests_per_second: float, sleep: Sleep = asyncio.sleep) -> None:
        self._interval = 1.0 / requests_per_second
        self._next_slot = 0.0
        self._lock = asyncio.Lock()
        self._sleep = sleep

    async def wait(self) -> None:
        async with self._lock:
            now = time.monotonic()
            delay = self._next_slot - now
            self._next_slot = max(now, self._next_slot) + self._interval
        if delay > 0:
            await self._sleep(delay)


class JsonClient:
    """Rate-limited, retrying JSON requests against one base URL."""

    def __init__(
        self,
        base_url: str,
        *,
        requests_per_second: float,
        timeout_seconds: float,
        max_retries: int,
        backoff_base_seconds: float,
        backoff_max_seconds: float,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Sleep = asyncio.sleep,
    ) -> None:
        self._http = httpx.AsyncClient(
            base_url=base_url,
            timeout=timeout_seconds,
            transport=transport,
            headers={"Accept": "application/json", "User-Agent": "marlowe-research/0.1"},
        )
        self._limiter = RateLimiter(requests_per_second, sleep)
        self._max_retries = max_retries
        self._backoff_base = backoff_base_seconds
        self._backoff_max = backoff_max_seconds
        self._sleep = sleep

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self._http.aclose()

    async def get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        """GET ``path`` and return the decoded JSON body."""
        return await self._request("GET", path, params=params)

    async def post(self, path: str, body: Any) -> Any:
        """POST a JSON body to ``path`` and return the decoded JSON response."""
        return await self._request("POST", path, json=body)

    def _backoff_seconds(self, attempt: int) -> float:
        """Full jitter: a uniform wait in [0, min(cap, base * 2**attempt)]."""
        ceiling = min(self._backoff_max, self._backoff_base * 2**attempt)
        return random.uniform(0, ceiling)

    async def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        for attempt in range(self._max_retries + 1):
            await self._limiter.wait()
            try:
                response = await self._http.request(method, path, **kwargs)
            except httpx.TransportError as error:
                failure = f"{type(error).__name__}: {error}"
            else:
                if response.status_code not in RETRYABLE_STATUS:
                    if response.is_error:
                        raise ApiError(
                            f"{method} {path} returned {response.status_code}: "
                            f"{response.text[:200]}"
                        )
                    return response.json()
                failure = f"HTTP {response.status_code}"
            if attempt == self._max_retries:
                raise ApiError(f"{method} {path} failed after {attempt + 1} attempts: {failure}")
            wait = self._backoff_seconds(attempt)
            logger.warning("%s %s: %s; retrying in %.1fs", method, path, failure, wait)
            await self._sleep(wait)
        raise AssertionError("unreachable")  # the loop always returns or raises
