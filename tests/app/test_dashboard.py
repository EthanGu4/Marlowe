from datetime import UTC, datetime
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from marlowe.config import get_settings
from marlowe.money import Micros, MicroShares
from marlowe.store.db import connect
from marlowe.store.markets import export_markets, upsert_markets
from marlowe.store.reports import ReportPaths, export_reports
from marlowe.store.violations import Ledger, record_scan_violations
from tests.factories import make_market

APP = str(Path(__file__).parents[2] / "marlowe" / "app" / "main.py")


def _run(data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> AppTest:
    monkeypatch.setenv("MARLOWE_DATA_DIR", str(data_dir))
    get_settings.cache_clear()
    return AppTest.from_file(APP, default_timeout=60).run()


def test_dashboard_opens_before_the_scanner_has_written_anything(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _run(tmp_path, monkeypatch)
    assert not app.exception
    assert any("No violations exported yet" in info.value for info in app.info)


def test_dashboard_reads_the_scanners_exports(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    connection = connect(tmp_path / "marlowe.duckdb")
    upsert_markets(connection, [make_market()], datetime(2026, 12, 23, tzinfo=UTC))
    record_scan_violations(
        connection,
        ledger=Ledger.PAIRS,
        scan_ts=datetime(2026, 12, 23, tzinfo=UTC),
        previous_scan_ts=None,
        checks=[],
        subjects_checked=3,
        buffer=Micros(0),
        min_size=MicroShares(0),
    )
    export_markets(connection, tmp_path / "markets.parquet")
    export_reports(connection, ReportPaths.under(tmp_path / "reports"))
    connection.close()
    app = _run(tmp_path, monkeypatch)
    assert not app.exception
    metrics = {metric.label: metric.value for metric in app.metric}
    assert metrics["Scans checked"] == "1"
    assert metrics["Markets tracked"] == "1"
