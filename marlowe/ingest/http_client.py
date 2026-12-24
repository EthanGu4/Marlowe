"""A polite JSON client shared by the venue adapters.

Every request waits its turn under a per-venue rate limit, and transient failures (HTTP 429,
5xx, timeouts, dropped connections) are retried with capped exponential backoff and jitter, so
many workers backing off at once do not retry in lockstep.

A 429 is treated differently from other failures: it says the whole client is over the venue's
limit, not that one request was unlucky. So the pause applies to every request sharing the rate
limiter, honours the venue's ``Retry-After`` header when it sends one, and is never close to zero.
"""

import asyncio
import logging
import random
import time
from collections.abc import Awaitable, Callable, Sequence
from types import TracebackType
from typing import Any, Self

import httpx

logger = logging.getLogger(__name__)

TOO_MANY_REQUESTS = 429
RETRYABLE_STATUS = frozenset({TOO_MANY_REQUESTS, 500, 502, 503, 504})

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

    def pause(self, seconds: float) -> None:
        """Hold back every waiting and future request for ``seconds`` from now."""
        self._next_slot = max(self._next_slot, time.monotonic() + seconds)


def retry_after_seconds(response: httpx.Response) -> float | None:
    """The venue's ``Retry-After`` delay in seconds, if it sent one as a number.

    The header may also carry an HTTP date; venues here send seconds when they send it at all,
    so a date (or junk) is ignored and the client falls back to its own backoff.
    """
    value = response.headers.get("Retry-After")
    if value is None:
        return None
    try:
        seconds = float(value)
    except ValueError:
        return None
    return seconds if seconds >= 0 else None


# A dict, or (key, value) pairs when a key repeats.
QueryParams = dict[str, Any] | Sequence[tuple[str, str]]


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

    async def get(self, path: str, params: QueryParams | None = None) -> Any:
        """GET ``path`` and return the decoded JSON body.

        ``params`` may be a list of pairs to repeat a key (``?id=a&id=b``).
        """
        return await self._request("GET", path, params=params)

    async def post(self, path: str, body: Any) -> Any:
        """POST a JSON body to ``path`` and return the decoded JSON response."""
        return await self._request("POST", path, json=body)

    def _backoff_ceiling(self, attempt: int) -> float:
        return min(self._backoff_max, self._backoff_base * 2**attempt)

    def _backoff_seconds(self, attempt: int) -> float:
        """Full jitter: a uniform wait in [0, ceiling]. Fine for one-off failures."""
        return random.uniform(0, self._backoff_ceiling(attempt))

    def _rate_limit_seconds(self, attempt: int, response: httpx.Response) -> float:
        """Wait after a 429: the venue's Retry-After, else equal jitter in [ceiling/2, ceiling].

        Full jitter can draw a pause near zero, which after a 429 just earns another 429.
        """
        requested = retry_after_seconds(response)
        if requested is not None:
            return min(requested, self._backoff_max)
        ceiling = self._backoff_ceiling(attempt)
        return ceiling / 2 + random.uniform(0, ceiling / 2)

    async def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        for attempt in range(self._max_retries + 1):
            await self._limiter.wait()
            wait: float | None = None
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
                if response.status_code == TOO_MANY_REQUESTS:
                    wait = self._rate_limit_seconds(attempt, response)
            if attempt == self._max_retries:
                raise ApiError(f"{method} {path} failed after {attempt + 1} attempts: {failure}")
            if wait is None:
                wait = self._backoff_seconds(attempt)
                logger.warning("%s %s: %s; retrying in %.1fs", method, path, failure, wait)
                await self._sleep(wait)
            else:
                # Over the limit: hold back every request on this client, this retry included.
                # The limiter does the waiting, at the top of the next attempt.
                logger.warning("%s %s: %s; pausing requests for %.1fs", method, path, failure, wait)
                self._limiter.pause(wait)
        raise AssertionError("unreachable")  # the loop always returns or raises
