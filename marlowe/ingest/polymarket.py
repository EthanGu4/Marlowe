"""Polymarket adapter: open Yes/No markets under the tracked tags, priced from the CLOB.

Gamma lists markets and their rules; the CLOB serves order books. Gamma also reports a best bid
and ask, but without sizes, so executable prices come from the books themselves.
"""

import logging
from collections.abc import AsyncIterator, Sequence
from datetime import UTC, datetime
from fractions import Fraction
from itertools import batched

from pydantic import ValidationError

from marlowe.clock import parse_utc
from marlowe.ingest.http_client import JsonClient
from marlowe.ingest.polymarket_schema import (
    BookLevel,
    GammaMarket,
    GammaMarketsPage,
    GammaTag,
    OrderBook,
)
from marlowe.ingest.source import VenueScan
from marlowe.market_data import Market, PriceLevel, Snapshot, Venue, market_id
from marlowe.money import parse_dollars, parse_shares

logger = logging.getLogger(__name__)

MARKETS_PAGE_LIMIT = 100  # documented maximum for GET /markets/keyset
BOOKS_BATCH_LIMIT = 500  # documented maximum token ids per POST /books


def _best_level(levels: list[BookLevel], best: str) -> PriceLevel | None:
    """The best bid (``best="max"``) or ask (``best="min"``) and its size.

    Chosen by price rather than list position, so a change in the API's sort order (the docs
    say best is last) cannot silently pick a worse price.
    """
    if not levels:
        return None
    choose = max if best == "max" else min
    level = choose(levels, key=lambda item: parse_dollars(item.price))
    return PriceLevel(parse_dollars(level.price), parse_shares(level.size))


def to_snapshot(market: GammaMarket, yes_book: OrderBook, no_book: OrderBook) -> Snapshot:
    """Top of book for both outcomes. Yes and No are separate tokens with separate books."""
    # The later of the two book times, so a snapshot never claims prices earlier than seen.
    millis = max(int(yes_book.timestamp), int(no_book.timestamp))
    ts = datetime.fromtimestamp(millis / 1000, tz=UTC)
    return Snapshot(
        market_id=market_id(Venue.POLYMARKET, market.condition_id),
        ts=ts,
        yes_bid=_best_level(yes_book.bids, "max"),
        yes_ask=_best_level(yes_book.asks, "min"),
        no_bid=_best_level(no_book.bids, "max"),
        no_ask=_best_level(no_book.asks, "min"),
        volume=None,  # Gamma reports volume in USDC, not shares; not stored for now
    )


def fee_rate(market: GammaMarket) -> Fraction | None:
    """The market's taker fee rate, 0 if fee-free, or None if the fee terms are unusable."""
    if not market.fees_enabled:
        return Fraction(0)
    schedule = market.fee_schedule
    if schedule is None or schedule.exponent != 1:
        return None
    return Fraction(str(schedule.rate))


def to_market(market: GammaMarket, category: str, rate: Fraction) -> Market:
    """Convert a Gamma market into a Marlowe market. The market key is its condition id."""
    event = market.events[0] if market.events else None
    return Market(
        id=market_id(Venue.POLYMARKET, market.condition_id),
        venue=Venue.POLYMARKET,
        event_id=event.id if event else market.id,
        event_title=event.title if event else market.question,
        question=market.question,
        rules_text=market.description,
        category=category,
        close_ts=parse_utc(market.end_date),
        status="active" if market.accepting_orders else "inactive",
        result=None,
        fee_rate=rate,
        # In a negRisk event at most one market resolves Yes, e.g. one nominee per party.
        outcome_label=market.group_item_title or market.question,
        exclusive_event=market.neg_risk,
        strike=None,
        underlying="",
    )


def is_tradable_yes_no(market: GammaMarket) -> bool:
    """An open Yes/No market with an order book: the only shape Marlowe prices."""
    return (
        market.enable_order_book
        and not market.closed
        and market.outcomes == ["Yes", "No"]
        and market.clob_token_ids is not None
        and len(market.clob_token_ids) == 2
    )


class PolymarketSource:
    """Reads Polymarket's public Gamma and CLOB APIs. Caches tag labels between scans."""

    venue = Venue.POLYMARKET

    def __init__(
        self, gamma: JsonClient, clob: JsonClient, tag_ids: list[int], max_pages: int
    ) -> None:
        self._gamma = gamma
        self._clob = clob
        self._tag_ids = tag_ids
        self._max_pages = max_pages
        self._tag_labels: dict[int, str] = {}

    async def scan(self) -> VenueScan:
        """Fetch open Yes/No markets under the tracked tags and price them from the books."""
        listed: dict[str, tuple[GammaMarket, str, Fraction]] = {}
        unparseable: list[str] = []
        for tag_id in self._tag_ids:
            category = await self._tag_label(tag_id)
            async for market in self._open_markets(tag_id, unparseable):
                rate = fee_rate(market)
                if rate is None:
                    logger.warning("Skipping %s: unusable fee terms", market.condition_id)
                    continue
                # A market under two tags keeps the first tag's category.
                listed.setdefault(market.condition_id, (market, category, rate))

        books = await self._books([m.clob_token_ids or [] for m, _, _ in listed.values()])
        markets: list[Market] = []
        snapshots: list[Snapshot] = []
        without_books = 0
        for market, category, rate in listed.values():
            yes_token, no_token = market.clob_token_ids or ["", ""]
            if yes_token not in books or no_token not in books:
                without_books += 1
                logger.debug("No order book for %s; skipping this scan", market.condition_id)
                continue
            markets.append(to_market(market, category, rate))
            snapshots.append(to_snapshot(market, books[yes_token], books[no_token]))
        logger.info(
            "Polymarket: %d markets under tags %s; skipped %d without an order book "
            "and %d with missing or malformed fields",
            len(markets),
            self._tag_ids,
            without_books,
            len(unparseable),
        )
        return VenueScan(Venue.POLYMARKET, markets, snapshots)

    async def _tag_label(self, tag_id: int) -> str:
        if tag_id not in self._tag_labels:
            body = await self._gamma.get(f"/tags/{tag_id}")
            self._tag_labels[tag_id] = GammaTag.model_validate(body).label
        return self._tag_labels[tag_id]

    async def _open_markets(
        self, tag_id: int, unparseable: list[str]
    ) -> AsyncIterator[GammaMarket]:
        """Yield tradable open Yes/No markets under one tag, following the keyset cursor.

        Markets that fail validation (a few Gamma listings have no ``endDate``) are skipped
        and their ids appended to ``unparseable``, so the scan reports them in one line.
        """
        params: dict[str, str | int] = {
            "tag_id": tag_id,
            "closed": "false",
            "limit": MARKETS_PAGE_LIMIT,
        }
        seen_cursors: set[str] = set()
        for _ in range(self._max_pages):
            page = GammaMarketsPage.model_validate(await self._gamma.get("/markets/keyset", params))
            for raw in page.markets:
                try:
                    market = GammaMarket.model_validate(raw)
                except ValidationError as error:
                    unparseable.append(str(raw.get("id")))
                    logger.debug("Skipping Gamma market %s: %s", raw.get("id"), error)
                    continue
                if is_tradable_yes_no(market):
                    yield market
            cursor = page.next_cursor
            if not cursor or cursor in seen_cursors:
                return
            seen_cursors.add(cursor)
            params["after_cursor"] = cursor
        logger.error("Polymarket tag %d: stopped after %d pages", tag_id, self._max_pages)

    async def _books(self, token_pairs: Sequence[list[str]]) -> dict[str, OrderBook]:
        return await fetch_books(self._clob, [token for pair in token_pairs for token in pair])


async def fetch_books(clob: JsonClient, token_ids: Sequence[str]) -> dict[str, OrderBook]:
    """Order books for every token, fetched in batches, keyed by token id."""
    books: dict[str, OrderBook] = {}
    for batch in batched(token_ids, BOOKS_BATCH_LIMIT):
        body = await clob.post("/books", [{"token_id": token} for token in batch])
        for raw in body:
            book = OrderBook.model_validate(raw)
            books[book.asset_id] = book
    return books
