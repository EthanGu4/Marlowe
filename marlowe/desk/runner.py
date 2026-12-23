"""Running the paper desk after each round of checks: enter new trades, settle old ones.

Entering needs the scan *after* detection, so an episode first flagged in the latest scan
waits for the next one. Backfilled history is traded the same way, scan by scan, so the desk's
record never depends on when Marlowe happened to look.
"""

import logging
from collections import defaultdict
from collections.abc import Callable, Mapping
from datetime import datetime
from pathlib import Path

import duckdb
import polars as pl

from marlowe.clock import utc_now
from marlowe.desk.trades import (
    Detection,
    PaperTrade,
    PricedBundle,
    TradeStatus,
    enter_trade,
    settle_trade,
)
from marlowe.market_data import Market
from marlowe.money import Micros, MicroShares
from marlowe.store.desk import load_trades, save_trades, untraded_detections
from marlowe.store.parquet import read_snapshot_frame
from marlowe.store.violations import Ledger

logger = logging.getLogger(__name__)

# Prices one subject (a link or group id) in one scan; None if it is not mispriced there.
Repricer = Callable[[str, pl.DataFrame], PricedBundle | None]


def entry_scan(detected_ts: datetime, scan_times: list[datetime]) -> datetime | None:
    """The first scan strictly after detection: the earliest moment a trader could act."""
    return next((ts for ts in scan_times if ts > detected_ts), None)


def enter_new_trades(
    connection: duckdb.DuckDBPyConnection,
    scans: Mapping[datetime, list[Path]],
    repricers: Mapping[Ledger, Repricer],
    markets: Mapping[str, Market],
    *,
    buffer: Micros,
    min_size: MicroShares,
) -> list[PaperTrade]:
    """Enter (or record as gone) every flagged episode whose next scan is on disk."""
    scan_times = sorted(scans)
    waiting: dict[datetime, list[Detection]] = defaultdict(list)
    for detection in untraded_detections(connection):
        if detection.subject in repricers:
            entry = entry_scan(detection.detected_ts, scan_times)
            if entry is not None:
                waiting[entry].append(detection)
    trades = []
    for entry_ts, detections in sorted(waiting.items()):
        frame = read_snapshot_frame(scans[entry_ts])
        for detection in detections:
            bundle = repricers[detection.subject](detection.subject_id, frame)
            trades.append(
                enter_trade(detection, entry_ts, bundle, markets, buffer=buffer, min_size=min_size)
            )
    save_trades(connection, trades)
    return trades


def settle_open_trades(
    connection: duckdb.DuckDBPyConnection, markets: Mapping[str, Market]
) -> list[PaperTrade]:
    """Settle open trades whose markets have all resolved; log any that broke a guarantee."""
    results = {market.id: market.result for market in markets.values() if market.result}
    now = utc_now()
    changed = []
    for trade in load_trades(connection, TradeStatus.OPEN):
        settled = settle_trade(trade, results, now)
        if settled is not trade:
            changed.append(settled)
            if settled.status is TradeStatus.BROKEN:
                logger.error(
                    "Paper trade %s paid %d micro-dollars, below its guarantee of %d: "
                    "a link was wrong",
                    settled.id,
                    settled.settled_payout or 0,
                    settled.guaranteed_payout,
                )
    save_trades(connection, changed)
    return changed


def run_desk(
    connection: duckdb.DuckDBPyConnection,
    scans: Mapping[datetime, list[Path]],
    repricers: Mapping[Ledger, Repricer],
    markets: Mapping[str, Market],
    *,
    buffer: Micros,
    min_size: MicroShares,
) -> None:
    entered = enter_new_trades(
        connection, scans, repricers, markets, buffer=buffer, min_size=min_size
    )
    settled = settle_open_trades(connection, markets)
    if entered or settled:
        opened = sum(trade.status is TradeStatus.OPEN for trade in entered)
        logger.info(
            "Paper desk: %d entered, %d gone by the next scan, %d settled",
            opened,
            len(entered) - opened,
            len(settled),
        )
