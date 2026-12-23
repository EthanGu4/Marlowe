"""The violations table and the checked-scan ledgers: episodes of mispricing across scans.

An episode continues only if the pair or group was also violated in the scan just before this
one. A missed scan (the machine was asleep) therefore ends an episode: Marlowe cannot know the
mispricing lasted through a gap it never saw.

The pair check and the group check each keep a ledger of the scans they have processed, so
either can be rerun, or added later, and still backfill every scan on disk.
"""

from collections.abc import Sequence
from datetime import datetime
from enum import StrEnum
from typing import Protocol

import duckdb
import polars as pl

from marlowe.clock import from_storage, to_storage
from marlowe.money import Micros, MicroShares


class Ledger(StrEnum):
    """Which checker a scan was processed by; the value is what its violations are about."""

    PAIRS = "link"
    GROUPS = "group"
    LABELED = "labeled_link"  # hand-labeled cross-venue links

    @property
    def table(self) -> str:
        return _LEDGER_TABLES[self]


_LEDGER_TABLES = {
    Ledger.PAIRS: "checked_scans",
    Ledger.GROUPS: "checked_group_scans",
    Ledger.LABELED: "checked_labeled_scans",
}


class CheckedBundle(Protocol):
    """What a pair or group check reports about one bundle in one scan."""

    @property
    def subject_id(self) -> str: ...
    @property
    def gross_edge_per_share(self) -> Micros: ...
    @property
    def net_edge_per_share(self) -> Micros: ...
    @property
    def net_edge(self) -> Micros: ...
    @property
    def size(self) -> MicroShares: ...
    def is_flagged(self, buffer: Micros, min_size: MicroShares) -> bool: ...


def record_scan_violations(
    connection: duckdb.DuckDBPyConnection,
    *,
    ledger: Ledger,
    scan_ts: datetime,
    previous_scan_ts: datetime | None,
    checks: Sequence[CheckedBundle],
    subjects_checked: int,
    buffer: Micros,
    min_size: MicroShares,
) -> int:
    """Extend or open an episode for each violation in one scan; return how many were flagged.

    Runs in one transaction with the ledger row, so a crash never half-records a scan.
    """
    flags = [check.is_flagged(buffer, min_size) for check in checks]
    frame = pl.DataFrame(
        {
            "link_id": [check.subject_id for check in checks],
            "gross": [check.gross_edge_per_share for check in checks],
            "net_per_share": [check.net_edge_per_share for check in checks],
            "net": [check.net_edge for check in checks],
            "size": [check.size for check in checks],
            "flagged": [int(flag) for flag in flags],
        },
        schema={
            "link_id": pl.String,
            "gross": pl.Int64,
            "net_per_share": pl.Int64,
            "net": pl.Int64,
            "size": pl.Int64,
            "flagged": pl.Int32,
        },
    )
    now = to_storage(scan_ts)
    previous = to_storage(previous_scan_ts) if previous_scan_ts is not None else None
    connection.execute("BEGIN TRANSACTION")
    try:
        connection.register("scan_violations", frame.to_arrow())
        if previous is not None:
            connection.execute(
                """
                UPDATE violations SET
                    last_seen_ts = ?,
                    scans_seen = scans_seen + 1,
                    max_gross_edge_per_share = greatest(max_gross_edge_per_share, s.gross),
                    max_net_edge_per_share = greatest(max_net_edge_per_share, s.net_per_share),
                    max_net_edge = greatest(max_net_edge, s.net),
                    max_size = greatest(max_size, s.size),
                    flagged_scans = flagged_scans + s.flagged,
                    first_flagged_ts = coalesce(
                        first_flagged_ts, CASE WHEN s.flagged > 0 THEN ?::TIMESTAMP END
                    )
                FROM scan_violations s
                WHERE violations.link_id = s.link_id AND violations.last_seen_ts = ?
                    AND violations.subject = ?
                """,
                [now, now, previous, str(ledger)],
            )
        connection.execute(
            """
            INSERT INTO violations
            SELECT s.link_id || '@' || strftime(?, '%Y%m%dT%H%M%S'), s.link_id, ?, ?, 1,
                   s.gross, s.net_per_share, s.net, s.size, s.flagged, ?,
                   CASE WHEN s.flagged > 0 THEN ?::TIMESTAMP END
            FROM scan_violations s
            WHERE NOT EXISTS (
                SELECT 1 FROM violations v
                WHERE v.link_id = s.link_id AND v.last_seen_ts = ? AND v.subject = ?
            )
            """,
            [now, now, now, str(ledger), now, now, str(ledger)],
        )
        connection.execute(
            f"INSERT INTO {ledger.table} "  # table name from the enum, never from input
            "VALUES (?, ?, ?, ?, current_timestamp AT TIME ZONE 'UTC')",
            [now, subjects_checked, len(checks), sum(flags)],
        )
        connection.execute("COMMIT")
    except Exception:
        connection.execute("ROLLBACK")
        raise
    finally:
        connection.unregister("scan_violations")
    return sum(flags)


def restart_ledger_if_changed(
    connection: duckdb.DuckDBPyConnection, ledger: Ledger, fingerprint: str
) -> bool:
    """Forget a ledger's scans and violations when what it checks has changed.

    Returns whether it restarted. The next check then backfills every scan on disk.
    """
    rows = connection.execute(
        "SELECT fingerprint FROM ledger_state WHERE ledger = ?", [str(ledger)]
    ).fetchall()
    if rows and rows[0][0] == fingerprint:
        return False
    connection.execute("BEGIN TRANSACTION")
    try:
        connection.execute(f"DELETE FROM {ledger.table}")  # table name from the enum
        connection.execute("DELETE FROM violations WHERE subject = ?", [str(ledger)])
        connection.execute(
            "INSERT OR REPLACE INTO ledger_state VALUES (?, ?)", [str(ledger), fingerprint]
        )
        connection.execute("COMMIT")
    except Exception:
        connection.execute("ROLLBACK")
        raise
    return True


def checked_scan_times(connection: duckdb.DuckDBPyConnection, ledger: Ledger) -> set[datetime]:
    """Scans this checker has already processed."""
    rows = connection.execute(f"SELECT scan_ts FROM {ledger.table}").fetchall()
    return {from_storage(row[0]) for row in rows}
