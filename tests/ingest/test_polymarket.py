import json
import logging
from datetime import UTC, datetime
from fractions import Fraction

import httpx
import pytest

from marlowe.ingest.polymarket import PolymarketSource, fee_rate, to_snapshot
from marlowe.ingest.polymarket_schema import GammaMarket, OrderBook
from marlowe.market_data import PriceLevel, Venue
from marlowe.money import parse_dollars, parse_shares
from tests.fixtures.loader import load_fixture
from tests.ingest.fakes import fake_client

pytestmark = pytest.mark.anyio

MARKET_PAGES = {
    ("2", ""): "markets_politics_page1.json",
    ("2", "politics-page-2"): "markets_politics_page2.json",
    ("1", ""): "markets_sports.json",
}
BOOKS = load_fixture("polymarket", "books.json")


def gamma_api(request: httpx.Request) -> httpx.Response:
    if request.url.path.startswith("/tags/"):
        tag_id = request.url.path.removeprefix("/tags/")
        return httpx.Response(200, json=load_fixture("polymarket", f"tag_{tag_id}.json"))
    if request.url.path == "/markets/keyset":
        assert request.url.params["closed"] == "false"
        key = (request.url.params["tag_id"], request.url.params.get("after_cursor", ""))
        return httpx.Response(200, json=load_fixture("polymarket", MARKET_PAGES[key]))
    return httpx.Response(404)


def clob_api(request: httpx.Request) -> httpx.Response:
    assert request.url.path == "/books"
    wanted = {item["token_id"] for item in json.loads(request.content)}
    return httpx.Response(200, json=[book for book in BOOKS if book["asset_id"] in wanted])


def _source(tag_ids: list[int]) -> PolymarketSource:
    return PolymarketSource(fake_client(gamma_api), fake_client(clob_api), tag_ids, max_pages=10)


def _gamma_market(index: int = 0) -> GammaMarket:
    raw = load_fixture("polymarket", "markets_politics_page1.json")["markets"][index]
    return GammaMarket.model_validate(raw)


def _book(token_id: str) -> OrderBook:
    return OrderBook.model_validate(next(b for b in BOOKS if b["asset_id"] == token_id))


async def test_scan_follows_cursor_and_tags() -> None:
    result = await _source([2, 1]).scan()
    assert result.venue is Venue.POLYMARKET
    assert len(result.markets) == len(result.snapshots) == 5
    categories = {m.question: m.category for m in result.markets}
    assert categories["Will Pete Buttigieg win the 2028 Democratic presidential nomination?"] == (
        "Politics"
    )
    assert categories["Will Alexandre Pantoja become UFC champion in 2026?"] == "Sports"


async def test_market_takes_event_rules_and_fee_rate() -> None:
    result = await _source([2]).scan()
    market = result.markets[0]
    assert market.id.startswith("polymarket:0x")
    assert market.event_title == "Democratic Presidential Nominee 2028"
    assert market.fee_rate == Fraction(5, 100)
    assert market.rules_text
    assert market.close_ts.tzinfo is UTC
    assert market.outcome_label == "Gavin Newsom"
    assert market.exclusive_event is True  # negRisk: one nominee wins
    assert market.strike is None


def test_fee_free_market_has_zero_rate() -> None:
    raw = load_fixture("polymarket", "markets_sports.json")["markets"][0]
    assert fee_rate(GammaMarket.model_validate(raw)) == 0


def test_unusable_fee_schedule_is_rejected() -> None:
    raw = load_fixture("polymarket", "markets_politics_page1.json")["markets"][0]
    raw["feeSchedule"] = {**raw["feeSchedule"], "exponent": 2}
    assert fee_rate(GammaMarket.model_validate(raw)) is None


def test_snapshot_uses_best_prices_from_each_token_book() -> None:
    market = _gamma_market()
    assert market.clob_token_ids is not None
    yes_token, no_token = market.clob_token_ids
    yes_book, no_book = _book(yes_token), _book(no_token)
    snapshot = to_snapshot(market, yes_book, no_book)

    best_yes_ask = min(yes_book.asks, key=lambda level: float(level.price))
    assert snapshot.yes_ask == PriceLevel(
        parse_dollars(best_yes_ask.price), parse_shares(best_yes_ask.size)
    )
    best_no_bid = max(no_book.bids, key=lambda level: float(level.price))
    assert snapshot.no_bid is not None
    assert snapshot.no_bid.price == parse_dollars(best_no_bid.price)
    assert snapshot.ts.tzinfo is UTC
    assert snapshot.ts > datetime(2026, 1, 1, tzinfo=UTC)


def test_empty_book_side_has_no_level() -> None:
    market = _gamma_market()
    assert market.clob_token_ids is not None
    yes_token, no_token = market.clob_token_ids
    empty = _book(yes_token).model_copy(update={"asks": []})
    assert to_snapshot(market, empty, _book(no_token)).yes_ask is None


async def test_malformed_market_is_skipped_not_fatal(caplog: pytest.LogCaptureFixture) -> None:
    def broken_gamma(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/markets/keyset":
            page = load_fixture("polymarket", "markets_sports.json")
            page["markets"][0].pop("conditionId")
            return httpx.Response(200, json=page)
        return gamma_api(request)

    source = PolymarketSource(fake_client(broken_gamma), fake_client(clob_api), [1], 10)
    with caplog.at_level(logging.INFO, logger="marlowe.ingest.polymarket"):
        result = await source.scan()
    assert len(result.markets) == 1
    warnings = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert warnings == []  # reported once in the summary, not as a warning per market
    assert "1 with missing or malformed fields" in caplog.text
