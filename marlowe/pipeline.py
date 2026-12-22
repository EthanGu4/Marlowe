"""The steps after ingest: keep structural links current, then check every unchecked scan.

``marlowe check`` runs both once; ``marlowe scan`` runs them after every scan with one
long-lived ``StructuralLinks``, which re-derives links only for events whose markets or rules
changed since the last scan. Checking walks snapshot files in time order, so the first run
also backfills all history already on disk.
"""

import hashlib
import logging
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

import duckdb

from marlowe.checks.violations import CheckableLinks, find_violations
from marlowe.clock import utc_now
from marlowe.links.link import Link
from marlowe.links.structural import find_structural_links
from marlowe.market_data import Market
from marlowe.money import Micros, MicroShares
from marlowe.store.links import save_links
from marlowe.store.markets import load_markets
from marlowe.store.parquet import list_scans, read_snapshot_frame
from marlowe.store.violations import checked_scan_times, record_scan_violations

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CheckRun:
    scans_checked: int
    violations: int
    flagged: int


def _event_fingerprint(markets: Iterable[Market]) -> str:
    """Changes whenever a market joins or leaves the event or any market's rules change."""
    parts = sorted(f"{market.id}|{market.rules_hash}|{market.outcome_label}" for market in markets)
    return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()


@dataclass
class StructuralLinks:
    """Structural links among open markets, kept current event by event."""

    _fingerprints: dict[tuple[str, str], str] = field(default_factory=dict)
    _links: dict[tuple[str, str], list[Link]] = field(default_factory=dict)

    def refresh(self, connection: duckdb.DuckDBPyConnection) -> list[Link]:
        """Re-derive links for changed events, save them, and return every verified link."""
        events: dict[tuple[str, str], list[Market]] = defaultdict(list)
        for market in load_markets(connection, active_only=True):
            events[(market.venue, market.event_id)].append(market)

        changed: list[Link] = []
        for key, markets in events.items():
            fingerprint = _event_fingerprint(markets)
            if self._fingerprints.get(key) != fingerprint:
                self._fingerprints[key] = fingerprint
                self._links[key] = find_structural_links(markets)
                changed.extend(self._links[key])
        for gone in self._links.keys() - events.keys():  # events no longer open
            del self._links[gone], self._fingerprints[gone]

        save_links(connection, changed, utc_now())
        verified = [link for links in self._links.values() for link in links if link.verified]
        total = sum(len(links) for links in self._links.values())
        logger.info(
            "Structural links: %d total, %d verified, %d re-derived",
            total,
            len(verified),
            len(changed),
        )
        return verified


def check_new_scans(
    connection: duckdb.DuckDBPyConnection,
    snapshots_dir: Path,
    links: list[Link],
    *,
    buffer: Micros,
    min_size: MicroShares,
) -> CheckRun:
    """Run the pair checks on every scan on disk that has not been checked yet, oldest first.

    Uses current markets and links for old scans too, so backfilled history is judged with
    today's rules; links whose rules changed are dropped rather than misapplied.
    """
    scans = list_scans(snapshots_dir)
    already_checked = checked_scan_times(connection)
    if all(scan_ts in already_checked for scan_ts in scans):
        return CheckRun(0, 0, 0)
    markets = {market.id: market for market in load_markets(connection, active_only=False)}
    checkable = CheckableLinks.build(links, markets)

    checked = violations = flagged = 0
    previous = None
    for scan_ts, paths in scans.items():
        if scan_ts not in already_checked:
            found = find_violations(checkable, read_snapshot_frame(paths))
            flagged += record_scan_violations(
                connection,
                scan_ts=scan_ts,
                previous_scan_ts=previous,
                checks=found,
                links_checked=len(checkable.links),
                buffer=buffer,
                min_size=min_size,
            )
            checked += 1
            violations += len(found)
        previous = scan_ts
    logger.info(
        "Checked %d scans against %d links: %d violations, %d flagged",
        checked,
        len(checkable.links),
        violations,
        flagged,
    )
    return CheckRun(checked, violations, flagged)
