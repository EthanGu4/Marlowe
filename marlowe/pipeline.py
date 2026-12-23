"""The steps after ingest: keep structural links and groups current, then check new scans.

``marlowe check`` runs both once; ``marlowe scan`` runs them after every scan with one
long-lived ``StructuralLinks``, which re-derives links and groups only for events whose markets
or rules changed since the last scan. Checking walks snapshot files in time order, so the first
run also backfills all history already on disk; the pair and group checks keep separate
ledgers, so each backfills on its own.
"""

import hashlib
import logging
from collections import defaultdict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import duckdb
import polars as pl

from marlowe.checks.group_violations import CheckableGroups, find_group_violations
from marlowe.checks.violations import CheckableLinks, find_violations
from marlowe.clock import utc_now
from marlowe.desk.runner import Repricer, run_desk
from marlowe.desk.trades import PricedBundle
from marlowe.links.groups import LinkGroup, find_exclusive_groups
from marlowe.links.labeled import links_fingerprint, links_from_labels
from marlowe.links.link import Link, LinkSource
from marlowe.links.structural import find_structural_links
from marlowe.market_data import Market
from marlowe.money import Micros, MicroShares
from marlowe.store.groups import save_groups
from marlowe.store.labeled_links import read_labeled_links
from marlowe.store.links import retire_links, save_links
from marlowe.store.markets import load_markets
from marlowe.store.parquet import list_scans, read_snapshot_frame
from marlowe.store.violations import (
    CheckedBundle,
    Ledger,
    checked_scan_times,
    record_scan_violations,
    restart_ledger_if_changed,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CheckRun:
    scans_checked: int
    violations: int
    flagged: int


@dataclass(frozen=True)
class StructuralFindings:
    """The verified links and groups among the open markets."""

    links: list[Link]
    groups: list[LinkGroup]


def _event_fingerprint(markets: Iterable[Market]) -> str:
    """Changes whenever a market joins or leaves the event or any market's rules change."""
    parts = sorted(f"{market.id}|{market.rules_hash}|{market.outcome_label}" for market in markets)
    return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()


@dataclass
class StructuralLinks:
    """Structural links and groups among open markets, kept current event by event."""

    _fingerprints: dict[tuple[str, str], str] = field(default_factory=dict)
    _links: dict[tuple[str, str], list[Link]] = field(default_factory=dict)
    _groups: dict[tuple[str, str], list[LinkGroup]] = field(default_factory=dict)

    def refresh(self, connection: duckdb.DuckDBPyConnection) -> StructuralFindings:
        """Re-derive changed events, save what they yield, and return everything verified."""
        events: dict[tuple[str, str], list[Market]] = defaultdict(list)
        for market in load_markets(connection, active_only=True):
            events[(market.venue, market.event_id)].append(market)

        changed_links: list[Link] = []
        changed_groups: list[LinkGroup] = []
        for key, markets in events.items():
            fingerprint = _event_fingerprint(markets)
            if self._fingerprints.get(key) != fingerprint:
                self._fingerprints[key] = fingerprint
                self._links[key] = find_structural_links(markets)
                self._groups[key] = find_exclusive_groups(markets)
                changed_links.extend(self._links[key])
                changed_groups.extend(self._groups[key])
        for gone in self._links.keys() - events.keys():  # events no longer open
            del self._links[gone], self._groups[gone], self._fingerprints[gone]

        now = utc_now()
        save_links(connection, changed_links, now)
        save_groups(connection, changed_groups, now)
        links = [link for found in self._links.values() for link in found if link.verified]
        groups = [group for found in self._groups.values() for group in found if group.verified]
        logger.info(
            "Structural links: %d total, %d verified, %d re-derived; groups: %d verified of %d",
            sum(len(found) for found in self._links.values()),
            len(links),
            len(changed_links),
            len(groups),
            sum(len(found) for found in self._groups.values()),
        )
        return StructuralFindings(links, groups)


def refresh_labeled_links(connection: duckdb.DuckDBPyConnection, export_path: Path) -> list[Link]:
    """The hand-labeled links from the research export, saved to the links table.

    Links a person has since taken back are marked unverified there.
    """
    links = links_from_labels(read_labeled_links(export_path))
    save_links(connection, links, utc_now())
    retired = retire_links(connection, LinkSource.HUMAN, (link.id for link in links))
    if retired:
        logger.info("Hand-labeled links: %d no longer claimed, marked unverified", retired)
    return links


Finder = Callable[[pl.DataFrame], Sequence[CheckedBundle]]


def _link_repricer(checkable: CheckableLinks) -> Repricer:
    """Prices one link in one scan, for the paper desk's entry a scan after detection."""

    def reprice(link_id: str, frame: pl.DataFrame) -> PricedBundle | None:
        link = checkable.links.get(link_id)
        if link is None:  # its rules changed since detection: never enter on old evidence
            return None
        found = find_violations(CheckableLinks.build([link], checkable.markets), frame)
        return found[0] if found else None

    return reprice


def _group_repricer(checkable: CheckableGroups) -> Repricer:
    def reprice(group_id: str, frame: pl.DataFrame) -> PricedBundle | None:
        group = checkable.groups.get(group_id)
        if group is None:
            return None
        found = find_group_violations(CheckableGroups.build([group], checkable.markets), frame)
        return found[0] if found else None

    return reprice


def _check_ledger(
    connection: duckdb.DuckDBPyConnection,
    ledger: Ledger,
    scans: dict[datetime, list[Path]],
    find: Finder,
    subjects: int,
    *,
    buffer: Micros,
    min_size: MicroShares,
) -> CheckRun:
    """Check every scan this ledger has not processed yet, oldest first."""
    already_checked = checked_scan_times(connection, ledger)
    checked = violations = flagged = 0
    previous = None
    for scan_ts, paths in scans.items():
        if scan_ts not in already_checked:
            found = find(read_snapshot_frame(paths))
            flagged += record_scan_violations(
                connection,
                ledger=ledger,
                scan_ts=scan_ts,
                previous_scan_ts=previous,
                checks=found,
                subjects_checked=subjects,
                buffer=buffer,
                min_size=min_size,
            )
            checked += 1
            violations += len(found)
        previous = scan_ts
    return CheckRun(checked, violations, flagged)


def check_new_scans(
    connection: duckdb.DuckDBPyConnection,
    snapshots_dir: Path,
    findings: StructuralFindings,
    labeled_links: Sequence[Link] = (),
    *,
    buffer: Micros,
    min_size: MicroShares,
) -> dict[Ledger, CheckRun]:
    """Run the pair, group and hand-labeled checks on every scan each has not checked yet.

    Uses current markets, links and groups for old scans too, so backfilled history is judged
    with today's rules; anything whose rules changed is dropped rather than misapplied. When
    the hand labels change, their ledger starts over and re-checks every scan.
    """
    if restart_ledger_if_changed(connection, Ledger.LABELED, links_fingerprint(labeled_links)):
        logger.info("Hand-labeled links changed: re-checking every scan against them")
    scans = list_scans(snapshots_dir)
    if all(scans.keys() <= checked_scan_times(connection, ledger) for ledger in Ledger):
        return {ledger: CheckRun(0, 0, 0) for ledger in Ledger}
    markets = {market.id: market for market in load_markets(connection, active_only=False)}
    pairs = CheckableLinks.build(findings.links, markets)
    groups = CheckableGroups.build(findings.groups, markets)
    labeled = CheckableLinks.build(labeled_links, markets)
    finders: dict[Ledger, tuple[Finder, int]] = {
        Ledger.PAIRS: (lambda frame: find_violations(pairs, frame), len(pairs.links)),
        Ledger.GROUPS: (lambda frame: find_group_violations(groups, frame), len(groups.groups)),
        Ledger.LABELED: (lambda frame: find_violations(labeled, frame), len(labeled.links)),
    }
    runs = {
        ledger: _check_ledger(
            connection, ledger, scans, find, subjects, buffer=buffer, min_size=min_size
        )
        for ledger, (find, subjects) in finders.items()
    }
    repricers = {
        Ledger.PAIRS: _link_repricer(pairs),
        Ledger.GROUPS: _group_repricer(groups),
        Ledger.LABELED: _link_repricer(labeled),
    }
    run_desk(connection, scans, repricers, markets, buffer=buffer, min_size=min_size)
    for ledger, run in runs.items():
        logger.info(
            "Checked %d scans against %d %ss: %d violations, %d flagged",
            run.scans_checked,
            finders[ledger][1],
            ledger,
            run.violations,
            run.flagged,
        )
    return runs
