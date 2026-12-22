import httpx
import pytest

from marlowe.ingest.http_client import ApiError, JsonClient, RateLimiter, retry_after_seconds

pytestmark = pytest.mark.anyio


class RecordedSleeps:
    """Stands in for asyncio.sleep so tests never wait, and records each requested pause."""

    def __init__(self) -> None:
        self.calls: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.calls.append(seconds)


def _client(handler: httpx.MockTransport, sleeps: RecordedSleeps, retries: int = 3) -> JsonClient:
    return JsonClient(
        "https://venue.test",
        requests_per_second=1000,
        timeout_seconds=1,
        max_retries=retries,
        backoff_base_seconds=0.5,
        backoff_max_seconds=4,
        transport=handler,
        sleep=sleeps,
    )


async def test_returns_decoded_json() -> None:
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json={"ok": True}))
    async with _client(transport, RecordedSleeps()) as client:
        assert await client.get("/markets", {"limit": 1}) == {"ok": True}


async def test_retries_rate_limits_then_succeeds() -> None:
    responses = iter([httpx.Response(429), httpx.Response(503), httpx.Response(200, json=[1])])
    transport = httpx.MockTransport(lambda request: next(responses))
    sleeps = RecordedSleeps()
    async with _client(transport, sleeps) as client:
        assert await client.get("/books") == [1]
    # Two backoff pauses (plus any tiny rate-limit pauses), each within the 4s cap.
    assert len(sleeps.calls) >= 2
    assert all(0 <= pause <= 4 for pause in sleeps.calls)


async def test_retries_transport_errors() -> None:
    calls = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        if calls["count"] == 1:
            raise httpx.ConnectError("connection reset", request=request)
        return httpx.Response(200, json={})

    async with _client(httpx.MockTransport(handler), RecordedSleeps()) as client:
        assert await client.get("/events") == {}
    assert calls["count"] == 2


async def test_gives_up_after_max_retries() -> None:
    transport = httpx.MockTransport(lambda request: httpx.Response(500))
    async with _client(transport, RecordedSleeps(), retries=2) as client:
        with pytest.raises(ApiError, match="after 3 attempts"):
            await client.get("/markets")


async def test_does_not_retry_client_errors() -> None:
    calls = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        return httpx.Response(400, text="bad cursor")

    async with _client(httpx.MockTransport(handler), RecordedSleeps()) as client:
        with pytest.raises(ApiError, match="400: bad cursor"):
            await client.get("/events")
    assert calls["count"] == 1


async def test_posts_json_body() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"echo": request.content.decode()})

    async with _client(httpx.MockTransport(handler), RecordedSleeps()) as client:
        reply = await client.post("/books", [{"token_id": "1"}])
    assert reply == {"echo": '[{"token_id":"1"}]'}


async def test_rate_limiter_spaces_back_to_back_requests() -> None:
    sleeps = RecordedSleeps()
    limiter = RateLimiter(requests_per_second=2, sleep=sleeps)
    for _ in range(3):
        await limiter.wait()
    # The first request goes at once; the next two wait for their half-second slots.
    assert len(sleeps.calls) == 2
    assert sleeps.calls[0] == pytest.approx(0.5, abs=0.05)
    assert sleeps.calls[1] == pytest.approx(1.0, abs=0.05)


async def test_rate_limit_waits_at_least_half_the_backoff_ceiling() -> None:
    # Full jitter could retry after ~0s and earn another 429; equal jitter never goes below
    # half the ceiling (base 0.5s doubled per attempt: ceilings 0.5, 1.0, 2.0).
    responses = iter([httpx.Response(429)] * 3 + [httpx.Response(200, json={})])
    transport = httpx.MockTransport(lambda request: next(responses))
    sleeps = RecordedSleeps()
    async with _client(transport, sleeps) as client:
        await client.get("/events")
    backoffs = [pause for pause in sleeps.calls if pause >= 0.2]
    assert len(backoffs) == 3
    for pause, ceiling in zip(backoffs, [0.5, 1.0, 2.0], strict=True):
        assert ceiling / 2 <= pause <= ceiling


async def test_rate_limit_honours_retry_after() -> None:
    responses = iter(
        [httpx.Response(429, headers={"Retry-After": "3"}), httpx.Response(200, json={})]
    )
    transport = httpx.MockTransport(lambda request: next(responses))
    sleeps = RecordedSleeps()
    async with _client(transport, sleeps) as client:
        await client.get("/events")
    assert any(2.9 <= pause <= 3.0 for pause in sleeps.calls)


async def test_rate_limit_pauses_the_shared_limiter() -> None:
    # Any request on the same client, not only the one that got the 429, waits out the pause.
    sleeps = RecordedSleeps()
    limiter = RateLimiter(requests_per_second=1000, sleep=sleeps)
    limiter.pause(2.0)
    await limiter.wait()
    assert len(sleeps.calls) == 1
    assert sleeps.calls[0] == pytest.approx(2.0, abs=0.05)


def test_retry_after_reads_seconds_and_ignores_dates() -> None:
    assert retry_after_seconds(httpx.Response(429, headers={"Retry-After": "1.5"})) == 1.5
    date = "Wed, 21 Oct 2026 07:28:00 GMT"
    assert retry_after_seconds(httpx.Response(429, headers={"Retry-After": date})) is None
    assert retry_after_seconds(httpx.Response(429)) is None
