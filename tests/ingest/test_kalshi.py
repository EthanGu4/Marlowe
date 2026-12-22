from datetime import UTC, datetime
from fractions import Fraction

import httpx
import pytest

from marlowe.ingest.kalshi import KalshiSource, to_snapshot
from marlowe.ingest.kalshi_schema import KalshiEventsPage
from marlowe.market_data import PriceLevel, Strike, StrikeType, Venue
from marlowe.money import parse_dollars, parse_shares
from tests.fixtures.loader import load_fixture
from tests.ingest.fakes import fake_client

pytestmark = pytest.mark.anyio

SERIES = load_fixture("kalshi", "series.json")["series"]
PAGES = {"": "events_page1.json", "page-2": "events_page2.json"}


def kalshi_api(request: httpx.Request) -> httpx.Response:
    """Answers /series by category and /events by cursor from the recorded fixtures."""
    if request.url.path == "/series":
        category = request.url.params["category"]
        return httpx.Response(
            200, json={"series": [s for s in SERIES if s["category"] == category]}
        )
    if request.url.path == "/events":
        assert request.url.params["status"] == "open"
        page = PAGES[request.url.params.get("cursor", "")]
        return httpx.Response(200, json=load_fixture("kalshi", page))
    return httpx.Response(404)


def _source(categories: list[str]) -> KalshiSource:
    return KalshiSource(
        fake_client(kalshi_api), categories, series_refresh_seconds=3600, max_pages=10
    )


async def test_scan_keeps_only_tracked_categories_across_pages() -> None:
    source = _source(["Sports", "Elections"])
    result = await source.scan()
    assert result.venue is Venue.KALSHI
    events = {market.event_id for market in result.markets}
    assert events == {"KXNFLCAREERPASSYDS-PMAHOMES", "KXNEWPOPE-70"}  # Economics dropped
    assert len(result.markets) == len(result.snapshots) == 5


async def test_scan_builds_market_from_event_and_series() -> None:
    result = await _source(["Sports"]).scan()
    market = next(m for m in result.markets if m.id.endswith("-50000"))
    assert market.id == "kalshi:KXNFLCAREERPASSYDS-PMAHOMES-50000"
    assert market.question.startswith("Patrick Mahomes Career Regular Season Passing Yards: ")
    assert market.category == "Sports"
    assert market.fee_rate == Fraction(1)
    assert market.result is None
    assert market.close_ts.tzinfo is UTC
    assert "Mahomes" in market.rules_text
    assert market.strike == Strike(StrikeType.GREATER, 49999.5, None)
    assert "football_player" in market.underlying
    assert market.exclusive_event is False


async def test_named_outcomes_have_no_strike() -> None:
    result = await _source(["Elections"]).scan()
    pope = result.markets[0]
    assert pope.strike is None  # "custom" strike: the outcome is a name
    assert pope.exclusive_event is True
    assert pope.outcome_label


async def test_series_list_is_cached_between_scans() -> None:
    calls: list[str] = []

    def counting_api(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        return kalshi_api(request)

    source = KalshiSource(fake_client(counting_api), ["Sports"], 3600, max_pages=10)
    await source.scan()
    await source.scan()
    assert calls.count("/series") == 1


async def test_stops_on_a_repeated_cursor() -> None:
    def looping_api(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/series":
            return kalshi_api(request)
        return httpx.Response(200, json={**load_fixture("kalshi", PAGES[""]), "cursor": "same"})

    source = KalshiSource(fake_client(looping_api), ["Sports"], 3600, max_pages=50)
    result = await source.scan()
    assert len(result.markets) == 3  # page one is read twice, deduplicated, then paging stops


def test_snapshot_mirrors_yes_book_into_no_side() -> None:
    page = KalshiEventsPage.model_validate(load_fixture("kalshi", PAGES[""]))
    market = page.events[0].markets[0]
    ts = datetime(2026, 12, 21, tzinfo=UTC)
    snapshot = to_snapshot(market, ts)
    yes_bid = parse_dollars(market.yes_bid_dollars)
    yes_ask = parse_dollars(market.yes_ask_dollars)
    assert snapshot.yes_ask == PriceLevel(yes_ask, parse_shares(market.yes_ask_size_fp))
    assert snapshot.no_ask == PriceLevel(
        parse_dollars("1") - yes_bid, parse_shares(market.yes_bid_size_fp)
    )
    assert snapshot.no_bid is not None
    assert snapshot.no_bid.price == parse_dollars("1") - yes_ask


def test_empty_side_of_book_has_no_level() -> None:
    page = KalshiEventsPage.model_validate(load_fixture("kalshi", PAGES[""]))
    empty = next(m for m in page.events[0].markets if m.yes_ask_size_fp == "0.00")
    snapshot = to_snapshot(empty, datetime(2026, 12, 21, tzinfo=UTC))
    assert snapshot.yes_ask is None
    assert snapshot.no_bid is None


async def test_series_with_another_primary_category_is_dropped() -> None:
    def loose_filter_api(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/series":
            return httpx.Response(200, json={"series": SERIES})  # ignores the category filter
        return kalshi_api(request)

    source = KalshiSource(fake_client(loose_filter_api), ["Sports"], 3600, max_pages=10)
    result = await source.scan()
    assert {market.category for market in result.markets} == {"Sports"}
