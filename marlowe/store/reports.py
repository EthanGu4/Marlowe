"""What the dashboard reads: violations, paper trades and check counts, exported after checks.

The scanner holds its database for as long as it runs, so the dashboard never opens it; these
small Parquet files are rewritten after every round of checks instead.
"""

from dataclasses import dataclass
from pathlib import Path

import duckdb

from marlowe.store.parquet_export import export_query

VIOLATIONS_QUERY = """
SELECT v.*, l.market_a, l.market_b, l.relation, l.source,
       g.market_ids AS group_market_ids, g.event_id AS group_event_id
FROM violations v
LEFT JOIN links l ON v.subject <> 'group' AND l.id = v.link_id
LEFT JOIN link_groups g ON v.subject = 'group' AND g.id = v.link_id
ORDER BY v.first_seen_ts, v.link_id
"""

CHECKED_SCANS_QUERY = """
SELECT 'link' AS subject, scan_ts, links_checked AS subjects_checked, violations, flagged
FROM checked_scans
UNION ALL
SELECT 'group', scan_ts, groups_checked, violations, flagged FROM checked_group_scans
UNION ALL
SELECT 'labeled_link', scan_ts, links_checked, violations, flagged FROM checked_labeled_scans
ORDER BY scan_ts, subject
"""


@dataclass(frozen=True)
class ReportPaths:
    violations: Path
    paper_trades: Path
    checked_scans: Path

    @classmethod
    def under(cls, reports_dir: Path) -> "ReportPaths":
        return cls(
            reports_dir / "violations.parquet",
            reports_dir / "paper_trades.parquet",
            reports_dir / "checked_scans.parquet",
        )


def export_reports(connection: duckdb.DuckDBPyConnection, paths: ReportPaths) -> None:
    export_query(connection, VIOLATIONS_QUERY, paths.violations)
    export_query(connection, "SELECT * FROM paper_trades ORDER BY entry_ts, id", paths.paper_trades)
    export_query(connection, CHECKED_SCANS_QUERY, paths.checked_scans)
