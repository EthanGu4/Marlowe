"""The steps after ingest: refresh structural links, then check every scan not yet checked.

``marlowe check`` runs both; ``marlowe scan`` runs them after every scan. Checking walks the
snapshot files in time order, so the first run also backfills all history already on disk.
"""

import logging
from dataclasses import dataclass
from pathlib import Path

import duckdb

from marlowe.checks.violations import find_violations
from marlowe.clock import utc_now
from marlowe.links.structural import find_structural_links
from marlowe.money import Micros, MicroShares
from marlowe.store.links import load_verified_links, save_links
from marlowe.store.markets import load_markets
from marlowe.store.parquet import list_scans, read_snapshots
from marlowe.store.violations import checked_scan_times, record_scan_violations

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class LinkRefresh:
    found: int
    verified: int


@dataclass(frozen=True)
class CheckRun:
    scans_checked: int
    violations: int
    flagged: int


def refresh_structural_links(connection: duckdb.DuckDBPyConnection) -> LinkRefresh:
    """Rediscover structural links among open markets and re-judge them on current rules."""
    links = find_structural_links(load_markets(connection, active_only=True))
    save_links(connection, links, utc_now())
    verified = sum(link.verified for link in links)
    logger.info("Structural links: %d found, %d verified", len(links), verified)
    return LinkRefresh(len(links), verified)


def check_new_scans(
    connection: duckdb.DuckDBPyConnection,
    snapshots_dir: Path,
    *,
    buffer: Micros,
    min_size: MicroShares,
) -> CheckRun:
    """Run the pair checks on every scan on disk that has not been checked yet, oldest first."""
    scans = list_scans(snapshots_dir)
    already_checked = checked_scan_times(connection)
    if all(scan_ts in already_checked for scan_ts in scans):
        return CheckRun(0, 0, 0)
    links = load_verified_links(connection)
    markets = {market.id: market for market in load_markets(connection, active_only=False)}

    checked = violations = flagged = 0
    previous = None
    for scan_ts, paths in scans.items():
        if scan_ts not in already_checked:
            snapshots = {snapshot.market_id: snapshot for snapshot in read_snapshots(paths)}
            found = find_violations(links, markets, snapshots)
            flagged += record_scan_violations(
                connection,
                scan_ts=scan_ts,
                previous_scan_ts=previous,
                checks=found,
                links_checked=len(links),
                buffer=buffer,
                min_size=min_size,
            )
            checked += 1
            violations += len(found)
        previous = scan_ts
    logger.info(
        "Checked %d scans against %d verified links: %d violations, %d flagged",
        checked,
        len(links),
        violations,
        flagged,
    )
    return CheckRun(checked, violations, flagged)
