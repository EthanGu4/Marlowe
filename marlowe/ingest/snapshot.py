"""One scan: read every venue, store its markets and write its price snapshots.

Venues are read concurrently. A venue that fails is logged and skipped for that scan, so a
Polymarket outage never costs the Kalshi data (and vice versa).
"""

import asyncio
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import duckdb

from marlowe.clock import utc_now
from marlowe.ingest.http_client import ApiError
from marlowe.ingest.source import MarketSource, VenueScan
from marlowe.store.markets import upsert_markets
from marlowe.store.parquet import write_snapshots

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ScanSummary:
    """How many markets each venue contributed, and which venues failed."""

    markets_by_venue: dict[str, int]
    failed_venues: list[str]


async def _scan_venue(source: MarketSource) -> VenueScan | None:
    try:
        return await source.scan()
    except (ApiError, ValueError) as error:
        logger.error("Scan of %s failed: %s", source.venue, error)
        return None


async def run_scan(
    sources: Sequence[MarketSource],
    connection: duckdb.DuckDBPyConnection,
    snapshots_dir: Path,
) -> ScanSummary:
    """Scan every venue once and persist what came back."""
    scan_ts = utc_now()
    results = await asyncio.gather(*(_scan_venue(source) for source in sources))
    counts: dict[str, int] = {}
    failed: list[str] = []
    for source, result in zip(sources, results, strict=True):
        if result is None:
            failed.append(str(source.venue))
            continue
        upsert_markets(connection, result.markets, scan_ts)
        write_snapshots(result.snapshots, snapshots_dir, scan_ts, source=str(result.venue))
        counts[str(result.venue)] = len(result.markets)
    logger.info("Scan at %s stored %s; failed: %s", scan_ts.isoformat(), counts, failed or "none")
    return ScanSummary(counts, failed)
