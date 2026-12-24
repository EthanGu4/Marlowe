"""Kalshi adapter: open binary markets in the tracked categories, with top of book.

Category and fee terms sit on the series, so a scan joins market -> event -> series. The series
list rarely changes and is large, so it is cached between scans.
"""

import json
import logging
from collections.abc import AsyncIterator
from datetime import datetime
from fractions import Fraction

from marlowe.clock import parse_utc, utc_now
from marlowe.ingest.http_client import JsonClient
from marlowe.ingest.kalshi_schema import (
    KalshiEvent,
    KalshiEventsPage,
    KalshiMarket,
    KalshiSeries,
    KalshiSeriesList,
)
from marlowe.ingest.source import VenueScan
from marlowe.market_data import (
    Market,
    PriceLevel,
    Snapshot,
    Strike,
    StrikeType,
    Venue,
    market_id,
)
from marlowe.money import ONE_DOLLAR, Micros, parse_dollars, parse_shares

logger = logging.getLogger(__name__)

# Fee types whose taker fee follows the quadratic curve in checks/fees.py.
QUADRATIC_FEE_TYPES = frozenset(
    {"quadratic", "quadratic_with_maker_fees", "quadratic_with_combo_maker_fees"}
)
EVENTS_PAGE_LIMIT = 200  # the documented maximum for GET /events


def _level(price_text: str, size_text: str) -> PriceLevel | None:
    """A best price with its size, or None when nothing rests there (Kalshi reports size 0)."""
    size = parse_shares(size_text)
    if size == 0:
        return None
    return PriceLevel(parse_dollars(price_text), size)


def _complement(level: PriceLevel | None) -> PriceLevel | None:
    """The same resting order seen from the other outcome.

    Kalshi keeps one book: a Yes bid at X is a No ask at $1 - X, and a Yes ask at X is a No bid
    at $1 - X (https://docs.kalshi.com/getting_started/orderbook_responses.md).
    """
    if level is None:
        return None
    return PriceLevel(Micros(ONE_DOLLAR - level.price), level.size)


def to_snapshot(market: KalshiMarket, ts: datetime) -> Snapshot:
    """Top of book for both outcomes, derived from the Yes side of Kalshi's single book."""
    yes_bid = _level(market.yes_bid_dollars, market.yes_bid_size_fp)
    yes_ask = _level(market.yes_ask_dollars, market.yes_ask_size_fp)
    return Snapshot(
        market_id=market_id(Venue.KALSHI, market.ticker),
        ts=ts,
        yes_bid=yes_bid,
        yes_ask=yes_ask,
        no_bid=_complement(yes_ask),
        no_ask=_complement(yes_bid),
        volume=parse_shares(market.volume_fp),
    )


def to_strike(market: KalshiMarket) -> Strike | None:
    """The numeric strike of a ladder market; None for named or structured outcomes."""
    if market.strike_type not in set(StrikeType):
        return None  # "custom" (a name) and "structured" (dates, etc.) carry no numbers
    return Strike(StrikeType(market.strike_type), market.floor_strike, market.cap_strike)


def to_market(event: KalshiEvent, market: KalshiMarket, series: KalshiSeries) -> Market:
    """Convert a Kalshi market, with its event and series, into a Marlowe market."""
    question = f"{event.title}: {market.yes_sub_title}" if market.yes_sub_title else event.title
    rules = "\n\n".join(part for part in (market.rules_primary, market.rules_secondary) if part)
    return Market(
        id=market_id(Venue.KALSHI, market.ticker),
        venue=Venue.KALSHI,
        event_id=event.event_ticker,
        event_title=event.title,
        question=question,
        rules_text=rules,
        category=series.category,
        close_ts=parse_utc(market.close_time),
        status=market.status,
        result=market.result or None,
        fee_rate=Fraction(str(series.fee_multiplier)),
        outcome_label=market.yes_sub_title,
        exclusive_event=event.mutually_exclusive,
        strike=to_strike(market),
        # Canonical text of the ids Kalshi puts in custom_strike (player, team, ...).
        underlying=json.dumps(market.custom_strike, sort_keys=True) if market.custom_strike else "",
    )


async def fetch_tracked_series(
    client: JsonClient, categories: list[str]
) -> dict[str, KalshiSeries]:
    """Every series whose primary category is tracked and whose fee Marlowe can compute."""
    series: dict[str, KalshiSeries] = {}
    for category in categories:
        body = await client.get("/series", {"category": category})
        for item in KalshiSeriesList.model_validate(body).series or []:
            if item.category not in categories:
                continue  # the filter also matches secondary categories; keep primaries
            if item.fee_type not in QUADRATIC_FEE_TYPES:
                logger.warning("Skipping series %s: fee type %s", item.ticker, item.fee_type)
                continue
            series[item.ticker] = item
    return series


class KalshiSource:
    """Reads Kalshi's public API. Holds the series cache between scans."""

    venue = Venue.KALSHI

    def __init__(
        self,
        client: JsonClient,
        categories: list[str],
        series_refresh_seconds: float,
        max_pages: int,
    ) -> None:
        self._client = client
        self._categories = categories
        self._series_refresh_seconds = series_refresh_seconds
        self._max_pages = max_pages
        self._series: dict[str, KalshiSeries] = {}
        self._series_fetched_at: datetime | None = None

    async def scan(self) -> VenueScan:
        """Fetch every open binary market in the tracked categories."""
        series = await self._tracked_series()
        markets: list[Market] = []
        snapshots: list[Snapshot] = []
        seen_tickers: set[str] = set()  # pages can overlap while listings change mid-scan
        async for page, fetched_at in self._open_event_pages():
            for event in page.events:
                event_series = series.get(event.series_ticker)
                if event_series is None:
                    continue
                for market in event.markets:
                    if market.market_type != "binary" or market.ticker in seen_tickers:
                        continue
                    seen_tickers.add(market.ticker)
                    markets.append(to_market(event, market, event_series))
                    snapshots.append(to_snapshot(market, fetched_at))
        logger.info("Kalshi: %d markets in %d tracked series", len(markets), len(series))
        return VenueScan(Venue.KALSHI, markets, snapshots)

    async def _tracked_series(self) -> dict[str, KalshiSeries]:
        """Series in the tracked categories, refreshed when the cache is stale."""
        now = utc_now()
        fresh = (
            self._series_fetched_at is not None
            and (now - self._series_fetched_at).total_seconds() < self._series_refresh_seconds
        )
        if fresh:
            return self._series
        self._series = await fetch_tracked_series(self._client, self._categories)
        self._series_fetched_at = now
        return self._series

    async def _open_event_pages(self) -> AsyncIterator[tuple[KalshiEventsPage, datetime]]:
        """Yield each page of open events with the time it was fetched.

        Paging stops on an empty cursor. A repeated cursor or too many pages also stops it, so
        a pagination bug can never loop forever (Kalshi documents that a bad cursor on some
        list endpoints silently restarts at page one).
        """
        params: dict[str, str | int | bool] = {
            "status": "open",
            "with_nested_markets": "true",
            "limit": EVENTS_PAGE_LIMIT,
        }
        seen_cursors: set[str] = set()
        for _ in range(self._max_pages):
            body = await self._client.get("/events", params)
            fetched_at = utc_now()
            page = KalshiEventsPage.model_validate(body)
            yield page, fetched_at
            if not page.cursor:
                return
            if page.cursor in seen_cursors:
                logger.error("Kalshi returned a repeated cursor; stopping pagination")
                return
            seen_cursors.add(page.cursor)
            params["cursor"] = page.cursor
        logger.error(
            "Kalshi events: stopped after %d pages without reaching the end", self._max_pages
        )
