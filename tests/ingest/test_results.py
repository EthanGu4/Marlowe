from typing import Any

import httpx
import pytest

from marlowe.ingest.results import fetch_results, kalshi_result, polymarket_result
from tests.fixtures.loader import load_fixture
from tests.ingest.fakes import fake_client

pytestmark = pytest.mark.anyio

KALSHI_FINALIZED = load_fixture("kalshi", "market_finalized.json")["market"]
# A real closed Gamma market whose outcomes are Over/Under, not Yes/No.
OVER_UNDER = load_fixture("polymarket", "market_closed_over_under.json")[0]


def _yes_no(prices: str, *, closed: bool = True) -> dict[str, Any]:
    """The recorded Gamma market rewritten as a Yes/No one, the only shape Marlowe holds."""
    return OVER_UNDER | {"outcomes": '["Yes", "No"]', "outcomePrices": prices, "closed": closed}


def test_reads_a_finalized_kalshi_result() -> None:
    assert kalshi_result(KALSHI_FINALIZED) == "no"


@pytest.mark.parametrize("status", ["active", "closed", "determined"])
def test_kalshi_result_waits_for_settlement(status: str) -> None:
    assert kalshi_result(KALSHI_FINALIZED | {"status": status}) is None


def test_reads_a_clean_polymarket_resolution_by_outcome_order() -> None:
    assert polymarket_result(_yes_no('["1", "0"]')) == "yes"
    assert polymarket_result(_yes_no('["0", "1"]')) == "no"


@pytest.mark.parametrize(
    "market",
    [
        _yes_no('["0.5", "0.5"]'),  # a 50-50 resolution pays neither side in full
        _yes_no('["1", "0"]', closed=False),  # trading stopped but not resolved
        OVER_UNDER,  # not a Yes/No market
    ],
)
def test_polymarket_ignores_anything_but_a_clean_yes_or_no(market: dict[str, Any]) -> None:
    assert polymarket_result(market) is None


def _venue(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/markets/RESOLVED":
        return httpx.Response(200, json={"market": KALSHI_FINALIZED})
    if request.url.path == "/markets/BROKEN":
        return httpx.Response(500)
    if request.url.path == "/markets" and request.url.params["condition_ids"] == "0xabc":
        return httpx.Response(200, json=[_yes_no('["1", "0"]')])
    return httpx.Response(200, json=[])


async def test_fetches_each_venue_and_skips_what_it_cannot_read() -> None:
    client = fake_client(_venue)
    results = await fetch_results(
        ["kalshi:RESOLVED", "kalshi:BROKEN", "polymarket:0xabc", "polymarket:0xmissing"],
        kalshi=client,
        gamma=client,
    )
    assert results == {"kalshi:RESOLVED": "no", "polymarket:0xabc": "yes"}
