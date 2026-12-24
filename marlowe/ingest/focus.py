"""The focused scan: only the markets in verified cross-venue links, every few seconds.

The broad scan reads every market every 5 minutes, which is too coarse to see which venue
moves first on news. This scan reads only the markets in hand-verified links plus the other
open markets of their events (every candidate in a nomination, not just the one labeled), so
the coherence engine sees whole events. That is about 1,600 markets, few enough to poll every
30 seconds within what the broad scan leaves of each venue's rate limit.

It never opens the database. The market list comes from the labeled links export and the
markets export, reread whenever either file changes. Snapshots are buffered and written
every few minutes, so the folder gains hundreds of files a day rather than thousands.
"""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from datetime import datetime
from itertools import batched
from pathlib import Path

from marlowe.clock import utc_now
from marlowe.ingest.http_client import JsonClient
from marlowe.ingest.kalshi import to_snapshot as kalshi_snapshot
from marlowe.ingest.kalshi_schema import KalshiMarket
from marlowe.ingest.polymarket import fetch_books, is_tradable_yes_no
from marlowe.ingest.polymarket import to_snapshot as polymarket_snapshot
from marlowe.ingest.polymarket_schema import GammaMarket
from marlowe.market_data import Snapshot, Venue
from marlowe.store.labeled_links import read_labeled_links
from marlowe.store.labels import Label
from marlowe.store.markets import read_market_events
from marlowe.store.parquet import write_snapshots

logger = logging.getLogger(__name__)

KALSHI_TICKERS_PER_REQUEST = 100  # comma-separated in GET /markets?tickers=
GAMMA_IDS_PER_REQUEST = 50  # repeated condition_ids in GET /markets
# Gamma returns 20 markets unless told otherwise, however many ids are asked for (seen live
# on 2026-12-24), so every lookup names its limit.
FOCUS_SOURCE = "focus"  # file name suffix: one file holds both venues


def focus_market_ids(labels: Iterable[Label], events: Mapping[str, str]) -> list[str]:
    """Every market in a hand-verified link, plus the other open markets of its event.

    ``events`` maps each open market to its event. A linked market missing from it (closed,
    or not exported yet) is still kept: the scan finds out for itself whether it trades.
    """
    linked = {market for label in labels for market in (label.market_a, label.market_b)}
    linked_events = {events[market] for market in linked if market in events}
    neighbours = {market for market, event in events.items() if event in linked_events}
    return sorted(linked | neighbours)


def venue_keys(market_ids: Iterable[str], venue: Venue) -> list[str]:
    """The venue's own ids (Kalshi tickers, Polymarket condition ids) for one venue."""
    prefix = f"{venue}:"
    return [
        market_id.removeprefix(prefix) for market_id in market_ids if market_id.startswith(prefix)
    ]


class FocusScanner:
    """Top of book for a fixed list of markets, from both venues' batch endpoints."""

    def __init__(self, kalshi: JsonClient, gamma: JsonClient, clob: JsonClient) -> None:
        self._kalshi = kalshi
        self._gamma = gamma
        self._clob = clob
        # Polymarket books are keyed by token, so each market's Yes and No tokens are looked
        # up once and kept; forget_markets() drops them so closed markets fall out.
        self._gamma_markets: dict[str, GammaMarket] = {}

    def forget_markets(self) -> None:
        """Look every Polymarket market up again on the next scan."""
        self._gamma_markets.clear()

    async def kalshi_snapshots(self, tickers: Sequence[str]) -> list[Snapshot]:
        """Open Kalshi markets among ``tickers``, priced from the list endpoint."""
        snapshots = []
        for batch in batched(tickers, KALSHI_TICKERS_PER_REQUEST):
            body = await self._kalshi.get("/markets", params={"tickers": ",".join(batch)})
            seen = utc_now()
            for raw in body.get("markets", []):
                market = KalshiMarket.model_validate(raw)
                if market.status == "active":
                    snapshots.append(kalshi_snapshot(market, seen))
        return snapshots

    async def polymarket_snapshots(self, condition_ids: Sequence[str]) -> list[Snapshot]:
        """Open Polymarket Yes/No markets among ``condition_ids``, priced from their books."""
        await self._look_up(condition_ids)
        markets = [self._gamma_markets[c] for c in condition_ids if c in self._gamma_markets]
        books = await fetch_books(self._clob, [t for m in markets for t in m.clob_token_ids or []])
        snapshots = []
        for market in markets:
            yes_token, no_token = market.clob_token_ids or ["", ""]
            if yes_token in books and no_token in books:
                snapshots.append(polymarket_snapshot(market, books[yes_token], books[no_token]))
        return snapshots

    async def _look_up(self, condition_ids: Sequence[str]) -> None:
        unknown = [c for c in condition_ids if c not in self._gamma_markets]
        for batch in batched(unknown, GAMMA_IDS_PER_REQUEST):
            found = await self._gamma.get(
                "/markets",
                params=[("limit", str(len(batch))), *(("condition_ids", c) for c in batch)],
            )
            for raw in found:
                market = GammaMarket.model_validate(raw)
                if is_tradable_yes_no(market):
                    self._gamma_markets[market.condition_id] = market

    async def scan(self, market_ids: Sequence[str]) -> list[Snapshot]:
        """Both venues at once; a venue that fails is logged and skipped this time."""
        results = await asyncio.gather(
            self.kalshi_snapshots(venue_keys(market_ids, Venue.KALSHI)),
            self.polymarket_snapshots(venue_keys(market_ids, Venue.POLYMARKET)),
            return_exceptions=True,
        )
        snapshots: list[Snapshot] = []
        for venue, result in zip((Venue.KALSHI, Venue.POLYMARKET), results, strict=True):
            if isinstance(result, BaseException):
                logger.warning("Focused scan of %s failed: %r", venue, result)
            else:
                snapshots.extend(result)
        return snapshots


def _modified(path: Path) -> float | None:
    return path.stat().st_mtime if path.exists() else None


class LinkedMarkets:
    """The focus list, rebuilt whenever the labeled links or markets export changes."""

    def __init__(self, links_path: Path, markets_path: Path) -> None:
        self._links_path = links_path
        self._markets_path = markets_path
        self._stamps: tuple[float | None, float | None] | None = None
        self.market_ids: list[str] = []

    def refresh(self) -> bool:
        """Rebuild if either export changed; True when the list was rebuilt."""
        stamps = (_modified(self._links_path), _modified(self._markets_path))
        if stamps == self._stamps:
            return False
        self._stamps = stamps
        before = len(self.market_ids)
        labels = read_labeled_links(self._links_path)
        self.market_ids = focus_market_ids(labels, read_market_events(self._markets_path))
        if len(self.market_ids) != before:
            logger.info(
                "Focused scan: %d markets (verified links and their events)", len(self.market_ids)
            )
        return True


async def focus_forever(
    scanner: FocusScanner,
    linked: LinkedMarkets,
    focus_dir: Path,
    *,
    interval_seconds: float,
    flush_seconds: float,
    refresh_seconds: float,
    max_scans: int | None = None,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> None:
    """Scan every ``interval_seconds``; write the buffer every ``flush_seconds`` and on exit.

    ``refresh_seconds`` sets how often Polymarket markets are looked up again, so ones that
    closed drop out. As in the broad scan, an error ends only that scan.
    """
    buffer: list[Snapshot] = []
    buffer_start: datetime | None = None
    last_flush = last_refresh = time.monotonic()
    scans = 0

    def flush() -> None:
        nonlocal buffer, buffer_start
        if buffer and buffer_start is not None:
            path = write_snapshots(buffer, focus_dir, buffer_start, source=FOCUS_SOURCE)
            logger.info("Focused scan: wrote %d snapshots to %s", len(buffer), path)
        buffer, buffer_start = [], None

    try:
        while max_scans is None or scans < max_scans:
            started = time.monotonic()
            try:
                # A new list only adds lookups for markets not seen yet; the full lookup is
                # redone on a timer, since the markets export changes every broad scan.
                linked.refresh()
                if started - last_refresh >= refresh_seconds:
                    scanner.forget_markets()
                    last_refresh = started
                if linked.market_ids:
                    buffer_start = buffer_start or utc_now()
                    buffer.extend(await scanner.scan(linked.market_ids))
                if started - last_flush >= flush_seconds:
                    flush()
                    last_flush = started
            except Exception:
                logger.exception("Focused scan failed; retrying at the next interval")
            scans += 1
            if max_scans is not None and scans >= max_scans:
                break
            await sleep(max(0.0, interval_seconds - (time.monotonic() - started)))
    finally:
        flush()  # Ctrl+C or the last test scan must not lose what is buffered
