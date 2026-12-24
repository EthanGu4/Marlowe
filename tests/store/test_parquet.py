from datetime import UTC, datetime
from pathlib import Path

import duckdb

from marlowe.market_data import PriceLevel, Snapshot
from marlowe.money import Micros, MicroShares
from marlowe.store.parquet import (
    create_snapshots_view,
    list_scans,
    read_snapshots,
    write_snapshots,
)

SCAN = datetime(2026, 12, 21, 12, 5, 0, tzinfo=UTC)


def _snapshot(market_id: str, yes_ask: int | None) -> Snapshot:
    ask = None if yes_ask is None else PriceLevel(Micros(yes_ask), MicroShares(5_000_000))
    return Snapshot(
        market_id=market_id,
        ts=SCAN,
        yes_bid=PriceLevel(Micros(240_000), MicroShares(1_000_000)),
        yes_ask=ask,
        no_bid=None,
        no_ask=None,
        volume=MicroShares(0),
    )


def test_write_then_read_back_through_view(tmp_path: Path) -> None:
    path = write_snapshots(
        [_snapshot("kalshi:A", 250_000), _snapshot("kalshi:B", None)], tmp_path, SCAN, "kalshi"
    )
    assert path == tmp_path / "date=2026-12-21" / "120500-kalshi.parquet"

    connection = duckdb.connect()
    create_snapshots_view(connection, tmp_path)
    rows = connection.execute(
        "SELECT market_id, yes_ask, yes_ask_size, no_ask, date FROM snapshots ORDER BY market_id"
    ).fetchall()
    assert [row[:4] for row in rows] == [
        ("kalshi:A", 250_000, 5_000_000, None),
        ("kalshi:B", None, None, None),
    ]
    assert str(rows[0][4]) == "2026-12-21"


def test_empty_scan_writes_no_file(tmp_path: Path) -> None:
    assert write_snapshots([], tmp_path, SCAN, "kalshi") is None
    assert not any(tmp_path.iterdir())


def test_view_works_on_a_read_only_database(tmp_path: Path) -> None:
    write_snapshots([_snapshot("kalshi:A", 250_000)], tmp_path / "snapshots", SCAN, "kalshi")
    duckdb.connect(str(tmp_path / "db.duckdb")).close()
    read_only = duckdb.connect(str(tmp_path / "db.duckdb"), read_only=True)
    create_snapshots_view(read_only, tmp_path / "snapshots")
    assert read_only.execute("SELECT count(*) FROM snapshots").fetchone() == (1,)


def test_scans_are_listed_in_order_and_read_back(tmp_path: Path) -> None:
    later = SCAN.replace(minute=10)
    write_snapshots([_snapshot("kalshi:A", 250_000)], tmp_path, later, "kalshi")
    write_snapshots([_snapshot("kalshi:A", 260_000)], tmp_path, SCAN, "kalshi")
    write_snapshots([_snapshot("polymarket:B", None)], tmp_path, SCAN, "polymarket")

    scans = list_scans(tmp_path)
    assert list(scans) == [SCAN, later]
    assert len(scans[SCAN]) == 2

    snapshots = read_snapshots(scans[SCAN])
    assert {s.market_id: s for s in snapshots} == {
        "kalshi:A": _snapshot("kalshi:A", 260_000),
        "polymarket:B": _snapshot("polymarket:B", None),
    }


FILTER_SCAN_TS = datetime(2026, 12, 24, 1, 0, tzinfo=UTC)


def test_reads_only_the_markets_asked_for(tmp_path: Path) -> None:
    snapshots = [
        Snapshot("kalshi:A", FILTER_SCAN_TS, None, None, None, None, None),
        Snapshot("kalshi:B", FILTER_SCAN_TS, None, None, None, None, None),
    ]
    path = write_snapshots(snapshots, tmp_path, FILTER_SCAN_TS, source="kalshi")
    assert path is not None
    assert [s.market_id for s in read_snapshots([path], {"kalshi:B"})] == ["kalshi:B"]
