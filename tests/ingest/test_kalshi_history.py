from datetime import UTC, datetime, timedelta

import httpx
import pytest

from marlowe.ingest.kalshi_history import (
    active_series,
    candle_window,
    fetch_series_history,
    fetch_settled_events,
    ticker_chunks,
    to_history_quotes,
)
from marlowe.ingest.kalshi_schema import (
    KalshiCandle,
    KalshiCandleSide,
    KalshiEventsPage,
    KalshiMarket,
    KalshiSeries,
)
from marlowe.money import parse_dollars
from tests.fixtures.loader import load_fixture
from tests.ingest.fakes import fake_client

pytestmark = pytest.mark.anyio

SINCE = datetime(2026, 12, 10, tzinfo=UTC)
SERIES = KalshiSeries(
    ticker="KXNBAGAME",
    title="NBA games",
    category="Sports",
    fee_type="quadratic",
    fee_multiplier=1,
)
GAME = "KXNBAGAME-26DEC23GSWLAC"


def history_api(request: httpx.Request) -> httpx.Response:
    """Settled events from the fixture; candles only for the tickers asked for."""
    if request.url.path == "/events":
        assert request.url.params["status"] == "settled"
        return httpx.Response(200, json=load_fixture("kalshi", "events_settled.json"))
    if request.url.path == "/markets/candlesticks":
        wanted = set(request.url.params["market_tickers"].split(","))
        body = load_fixture("kalshi", "candlesticks_game.json")
        markets = [m for m in body["markets"] if m["market_ticker"] in wanted]
        return httpx.Response(200, json={"markets": markets})
    return httpx.Response(404)


def _game_markets() -> list[KalshiMarket]:
    page = KalshiEventsPage.model_validate(load_fixture("kalshi", "events_settled.json"))
    return next(event for event in page.events if event.event_ticker == GAME).markets


async def test_settled_events_skip_lone_markets_and_come_newest_first() -> None:
    events = await fetch_settled_events(fake_client(history_api), "KXNBAGAME", SINCE, limit=5)
    assert [event.event_ticker for event in events] == [GAME, "KXNBAGAME-26DEC23DENLAL"]


async def test_settled_events_keep_only_the_newest_up_to_the_limit() -> None:
    events = await fetch_settled_events(fake_client(history_api), "KXNBAGAME", SINCE, limit=1)
    assert [event.event_ticker for event in events] == [GAME]


def test_candle_window_starts_at_the_hour_of_the_first_open() -> None:
    start, end = candle_window(_game_markets(), timedelta(days=14))
    assert datetime.fromtimestamp(start, UTC) == datetime(2026, 12, 20, 3, tzinfo=UTC)
    assert datetime.fromtimestamp(end, UTC) == datetime(2026, 12, 24, 6, 7, 54, tzinfo=UTC)


def test_candle_window_reaches_back_at_most_the_window() -> None:
    start, end = candle_window(_game_markets(), timedelta(days=1))
    assert end - start <= 25 * 3600  # one day, plus up to an hour from starting on the hour


def test_ticker_chunks_keep_each_request_under_the_candle_cap() -> None:
    tickers = [f"T{i}" for i in range(100)]
    chunks = ticker_chunks(tickers, 0, 199 * 3600)  # 200 hourly candles per market
    assert [len(chunk) for chunk in chunks] == [50, 50]
    assert [ticker for chunk in chunks for ticker in chunk] == tickers


def test_ticker_chunks_send_one_market_at_a_time_over_long_windows() -> None:
    assert ticker_chunks(["A", "B"], 0, 20_000 * 3600) == [["A"], ["B"]]


def test_quotes_stop_at_the_close_and_read_empty_sides_as_missing() -> None:
    market = _game_markets()[0]  # closes 2026-12-24 06:07:54
    hour = int(datetime(2026, 12, 24, 5, tzinfo=UTC).timestamp())

    def candle(ts: int, bid: str | None, ask: str | None) -> KalshiCandle:
        return KalshiCandle(
            end_period_ts=ts,
            yes_bid=KalshiCandleSide(close_dollars=bid),
            yes_ask=KalshiCandleSide(close_dollars=ask),
        )

    quotes = to_history_quotes(
        market,
        [
            candle(hour, "0.0000", "0.4500"),  # no bid
            candle(hour + 3600, "0.4000", "1.0000"),  # no ask
            candle(hour + 7200, "0.0000", "1.0000"),  # after the close
            candle(hour - 3600, "0.0000", "1.0000"),  # an empty book
        ],
    )
    assert [(q.bid, q.ask) for q in quotes] == [
        (None, parse_dollars("0.45")),
        (parse_dollars("0.40"), None),
    ]
    assert quotes[0].market_id == f"kalshi:{market.ticker}"


async def test_series_history_has_settled_markets_and_their_quotes() -> None:
    history = await fetch_series_history(
        fake_client(history_api),
        SERIES,
        since=SINCE,
        window=timedelta(days=14),
        max_events=5,
    )
    assert len(history.markets) == 4
    assert {m.result for m in history.markets} == {"yes", "no"}
    lac = [q for q in history.quotes if q.market_id == f"kalshi:{GAME}-LAC"]
    assert len(lac) == 4  # the fifth candle is after the close
    assert lac[-1].bid == parse_dollars("0.93")


def test_active_series_matches_event_prefixes_at_any_hyphen() -> None:
    tracked = {name: SERIES for name in ("KXNBAGAME", "KX-ODD", "KXDORMANT")}
    events = ["KXNBAGAME-26DEC23GSWLAC", "KX-ODD-27", "KXOTHER-1"]
    assert active_series(tracked, events) == ["KX-ODD", "KXNBAGAME"]
