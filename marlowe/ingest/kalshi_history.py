"""Settled Kalshi markets and their hourly quotes: the history fair prices are scored on.

* Settled events: ``GET /events?series_ticker=...&status=settled&with_nested_markets=true
  &min_close_ts=...``, each market with its result (seen live 2026-12-24).
* Quotes: ``GET /markets/candlesticks?market_tickers=a,b,...&start_ts&end_ts
  &period_interval=60``, one candle per hour with the Yes bid and ask at the hour's close.
  A request may return at most 10,000 candles across all its markets (the API's own error
  message, 2026-12-24), so an event's markets are fetched in chunks.

Only events with two or more settled binary markets are kept: a lone market has no link
inside its event for the coherence engine to use. Quotes stop at the market's close, so none
is taken once the outcome is public.
"""

import logging
import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from marlowe.clock import parse_utc
from marlowe.ingest.http_client import JsonClient
from marlowe.ingest.kalshi import EVENTS_PAGE_LIMIT, to_market
from marlowe.ingest.kalshi_schema import (
    KalshiCandle,
    KalshiCandlesPage,
    KalshiEvent,
    KalshiEventsPage,
    KalshiMarket,
    KalshiSeries,
)
from marlowe.market_data import HistoryQuote, Market, Venue, market_id
from marlowe.money import ONE_DOLLAR, Micros, parse_dollars

logger = logging.getLogger(__name__)

CANDLE_MINUTES = 60
HOUR_SECONDS = 3600
MAX_CANDLES_PER_REQUEST = 10_000
MAX_EVENT_PAGES = 50  # a series with more settled events than this in the window is cut off
SETTLED_RESULTS = ("yes", "no")  # anything else (a voided market) has nothing to score


@dataclass(frozen=True)
class SeriesHistory:
    series_ticker: str
    markets: list[Market]
    quotes: list[HistoryQuote]


def settled_markets(event: KalshiEvent) -> list[KalshiMarket]:
    """The event's binary markets that settled Yes or No."""
    return [
        market
        for market in event.markets
        if market.market_type == "binary" and market.result in SETTLED_RESULTS
    ]


def _event_close(event: KalshiEvent) -> datetime:
    return max(parse_utc(market.close_time) for market in event.markets)


def candle_window(markets: Sequence[KalshiMarket], window: timedelta) -> tuple[int, int]:
    """Unix seconds from the earliest open (at most ``window`` before the last close) to it."""
    end = max(parse_utc(market.close_time) for market in markets)
    opens = [parse_utc(market.open_time) for market in markets if market.open_time]
    start = max(min(opens, default=end - window), end - window)
    return int(start.timestamp()) // HOUR_SECONDS * HOUR_SECONDS, int(end.timestamp())


def ticker_chunks(tickers: Sequence[str], start: int, end: int) -> list[list[str]]:
    """Split tickers so each request asks for at most ``MAX_CANDLES_PER_REQUEST`` candles."""
    periods = math.ceil((end - start) / HOUR_SECONDS) + 1
    size = max(1, MAX_CANDLES_PER_REQUEST // periods)
    return [list(tickers[i : i + size]) for i in range(0, len(tickers), size)]


def _side(price_text: str | None, empty: Micros) -> Micros | None:
    """A candle's closing price; None if missing or at the value Kalshi uses for no orders."""
    if price_text is None:
        return None
    price = parse_dollars(price_text)
    return None if price == empty else price


def to_history_quotes(market: KalshiMarket, candles: Sequence[KalshiCandle]) -> list[HistoryQuote]:
    """One quote per hourly candle up to the market's close; hours with an empty book dropped."""
    close = parse_utc(market.close_time)
    quotes = []
    for candle in candles:
        ts = datetime.fromtimestamp(candle.end_period_ts, UTC)
        if ts > close:
            continue
        bid = _side(candle.yes_bid.close_dollars if candle.yes_bid else None, Micros(0))
        ask = _side(candle.yes_ask.close_dollars if candle.yes_ask else None, ONE_DOLLAR)
        if bid is None and ask is None:
            continue
        quotes.append(HistoryQuote(market_id(Venue.KALSHI, market.ticker), ts, bid, ask))
    return quotes


async def fetch_settled_events(
    client: JsonClient, series_ticker: str, since: datetime, limit: int
) -> list[KalshiEvent]:
    """The ``limit`` most recently closed events of a series with two or more settled markets."""
    params: dict[str, str | int] = {
        "series_ticker": series_ticker,
        "status": "settled",
        "with_nested_markets": "true",
        "limit": EVENTS_PAGE_LIMIT,
        "min_close_ts": int(since.timestamp()),
    }
    events: list[KalshiEvent] = []
    seen_cursors: set[str] = set()
    for _ in range(MAX_EVENT_PAGES):
        page = KalshiEventsPage.model_validate(await client.get("/events", params))
        events.extend(event for event in page.events if len(settled_markets(event)) >= 2)
        if not page.cursor or page.cursor in seen_cursors:
            break
        seen_cursors.add(page.cursor)
        params["cursor"] = page.cursor
    return sorted(events, key=_event_close, reverse=True)[:limit]


async def fetch_event_quotes(
    client: JsonClient, markets: Sequence[KalshiMarket], window: timedelta
) -> list[HistoryQuote]:
    """Hourly quotes for an event's markets, over one shared window."""
    start, end = candle_window(markets, window)
    by_ticker = {market.ticker: market for market in markets}
    quotes: list[HistoryQuote] = []
    for chunk in ticker_chunks(list(by_ticker), start, end):
        body = await client.get(
            "/markets/candlesticks",
            {
                "market_tickers": ",".join(chunk),
                "start_ts": start,
                "end_ts": end,
                "period_interval": CANDLE_MINUTES,
            },
        )
        for candles in KalshiCandlesPage.model_validate(body).markets:
            market = by_ticker.get(candles.market_ticker)
            if market is not None:
                quotes.extend(to_history_quotes(market, candles.candlesticks))
    return quotes


async def fetch_series_history(
    client: JsonClient,
    series: KalshiSeries,
    *,
    since: datetime,
    window: timedelta,
    max_events: int,
) -> SeriesHistory:
    """Settled markets of a series' recent events, with their hourly quotes before close."""
    markets: list[Market] = []
    quotes: list[HistoryQuote] = []
    for event in await fetch_settled_events(client, series.ticker, since, max_events):
        settled = settled_markets(event)
        markets.extend(to_market(event, market, series) for market in settled)
        quotes.extend(await fetch_event_quotes(client, settled, window))
    return SeriesHistory(series.ticker, markets, quotes)


def active_series(tracked: Mapping[str, KalshiSeries], event_tickers: Iterable[str]) -> list[str]:
    """Tracked series that list at least one open event today, sorted.

    Of Kalshi's ~10,000 tracked series most are dormant; asking each for settled events would
    take hours of requests for nothing. A series ticker is the event ticker's prefix up to a
    hyphen, and every hyphen is tried because a series ticker may hold one itself.
    """
    prefixes: set[str] = set()
    for ticker in event_tickers:
        parts = ticker.split("-")
        prefixes.update("-".join(parts[:end]) for end in range(1, len(parts)))
    return sorted(prefixes & tracked.keys())
