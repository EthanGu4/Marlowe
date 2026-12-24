"""Fair prices for every scan on disk: the history the coherence evaluation scores.

Each scan is priced on its own, from its own quotes only, so a fair price never uses anything
seen later. The graph itself is today's (links are facts about the rules, not about prices or
outcomes), which is recorded in the decisions log as the one thing carried backwards.
"""

import logging
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path

from marlowe.graph.build import MarketGraph
from marlowe.graph.coherence import coherent_prices
from marlowe.graph.prices import quoted_range
from marlowe.store.fair_prices import fair_prices_path, write_fair_prices
from marlowe.store.parquet import list_scans, read_snapshots

logger = logging.getLogger(__name__)


def unpriced_scans(snapshots_dir: Path, fair_dir: Path) -> dict[datetime, list[Path]]:
    """Scans with no fair-price file yet, oldest first."""
    return {
        scan_ts: paths
        for scan_ts, paths in list_scans(snapshots_dir).items()
        if not fair_prices_path(fair_dir, scan_ts).exists()
    }


def price_scans(
    graph: MarketGraph,
    scans: Mapping[datetime, list[Path]],
    fair_dir: Path,
) -> int:
    """Run the coherence engine on each scan and store its fair prices; returns how many."""
    priced = 0
    for scan_ts, paths in scans.items():
        quotes = {}
        for snapshot in read_snapshots(paths, graph.market_ids):
            if quote := quoted_range(snapshot):
                quotes[snapshot.market_id] = quote
        result = coherent_prices(graph.constraints, quotes)
        if not result.solved:
            logger.warning("Coherence: scan %s not priced; it is retried next time", scan_ts)
            continue
        write_fair_prices(result, scan_ts, fair_dir)
        priced += 1
    return priced


def update_fair_prices(
    graph: MarketGraph, snapshots_dir: Path, fair_dir: Path, *, limit: int | None
) -> int:
    """Price the newest unpriced scans, at most ``limit`` (None: all of them)."""
    waiting = unpriced_scans(snapshots_dir, fair_dir)
    newest = sorted(waiting, reverse=True)[:limit] if limit is not None else sorted(waiting)
    priced = price_scans(graph, {scan_ts: waiting[scan_ts] for scan_ts in newest}, fair_dir)
    if priced:
        logger.info(
            "Coherence: priced %d scans over %d markets and %d constraints (%d still waiting)",
            priced,
            len(graph.market_ids),
            len(graph.constraints),
            len(waiting) - priced,
        )
    return priced
