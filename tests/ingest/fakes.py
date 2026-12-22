"""Test doubles shared by the venue adapter tests."""

from collections.abc import Callable

import httpx

from marlowe.ingest.http_client import JsonClient


async def no_sleep(seconds: float) -> None:
    """Replaces asyncio.sleep so rate limiting and backoff cost no time in tests."""


def fake_client(handler: Callable[[httpx.Request], httpx.Response]) -> JsonClient:
    """A JsonClient whose requests are answered by ``handler`` instead of the network."""
    return JsonClient(
        "https://venue.test",
        requests_per_second=1000,
        timeout_seconds=1,
        max_retries=0,
        backoff_base_seconds=0.1,
        backoff_max_seconds=0.1,
        transport=httpx.MockTransport(handler),
        sleep=no_sleep,
    )
