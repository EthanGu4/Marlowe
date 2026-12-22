"""The violations and checked_scans tables: episodes of mispricing across scans.

An episode continues only if the pair was also violated in the scan just before this one.
A missed scan (the machine was asleep) therefore ends an episode: Marlowe cannot know the
mispricing lasted through a gap it never saw.
"""

from collections.abc import Sequence
from datetime import datetime

import duckdb
import polars as pl

from marlowe.checks.pairs import PairCheck
from marlowe.clock import from_storage, to_storage
from marlowe.money import Micros, MicroShares


def record_scan_violations(
    connection: duckdb.DuckDBPyConnection,
    *,
    scan_ts: datetime,
    previous_scan_ts: datetime | None,
    checks: Sequence[PairCheck],
    links_checked: int,
    buffer: Micros,
    min_size: MicroShares,
) -> int:
    """Extend or open an episode for each violation in one scan; return how many were flagged.

    Runs in one transaction with the checked_scans row, so a crash never half-records a scan.
    """
    flags = [check.is_flagged(buffer, min_size) for check in checks]
    frame = pl.DataFrame(
        {
            "link_id": [check.link_id for check in checks],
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
                    flagged_scans = flagged_scans + s.flagged
                FROM scan_violations s
                WHERE violations.link_id = s.link_id AND violations.last_seen_ts = ?
                """,
                [now, previous],
            )
        connection.execute(
            """
            INSERT INTO violations
            SELECT s.link_id || '@' || strftime(?, '%Y%m%dT%H%M%S'), s.link_id, ?, ?, 1,
                   s.gross, s.net_per_share, s.net, s.size, s.flagged
            FROM scan_violations s
            WHERE NOT EXISTS (
                SELECT 1 FROM violations v WHERE v.link_id = s.link_id AND v.last_seen_ts = ?
            )
            """,
            [now, now, now, now],
        )
        connection.execute(
            "INSERT INTO checked_scans VALUES (?, ?, ?, ?, current_timestamp AT TIME ZONE 'UTC')",
            [now, links_checked, len(checks), sum(flags)],
        )
        connection.execute("COMMIT")
    except Exception:
        connection.execute("ROLLBACK")
        raise
    finally:
        connection.unregister("scan_violations")
    return sum(flags)


def checked_scan_times(connection: duckdb.DuckDBPyConnection) -> set[datetime]:
    """Scans the checker has already processed."""
    rows = connection.execute("SELECT scan_ts FROM checked_scans").fetchall()
    return {from_storage(row[0]) for row in rows}
