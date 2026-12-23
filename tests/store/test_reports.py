from datetime import UTC, datetime
from pathlib import Path

import polars as pl

from marlowe.money import Micros, MicroShares
from marlowe.store.db import connect
from marlowe.store.reports import ReportPaths, export_reports
from marlowe.store.violations import Ledger, record_scan_violations

SEEN = datetime(2026, 12, 23, tzinfo=UTC)


def test_exports_every_report_even_when_empty(tmp_path: Path) -> None:
    connection = connect(tmp_path / "db.duckdb")
    record_scan_violations(
        connection,
        ledger=Ledger.LABELED,
        scan_ts=SEEN,
        previous_scan_ts=None,
        checks=[],
        subjects_checked=7,
        buffer=Micros(0),
        min_size=MicroShares(0),
    )
    paths = ReportPaths.under(tmp_path / "reports")
    export_reports(connection, paths)
    assert pl.read_parquet(paths.violations).is_empty()
    assert pl.read_parquet(paths.paper_trades).is_empty()
    scans = pl.read_parquet(paths.checked_scans)
    assert scans.select("subject", "subjects_checked").rows() == [("labeled_link", 7)]
