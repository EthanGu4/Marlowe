from datetime import UTC, datetime
from fractions import Fraction
from pathlib import Path

import pytest

from marlowe.ingest.http_client import ApiError
from marlowe.ingest.snapshot import run_scan, scan_forever
from marlowe.ingest.source import VenueScan
from marlowe.market_data import Market, PriceLevel, Snapshot, Venue
from marlowe.money import Micros, MicroShares
from marlowe.store.db import connect

pytestmark = pytest.mark.anyio

NOW = datetime(2026, 12, 21, 12, tzinfo=UTC)


class StaticSource:
    """A venue adapter that returns one fixed market, or fails on demand."""

    def __init__(self, venue: Venue, *, fail: bool = False) -> None:
        self.venue = venue
        self._fail = fail

    async def scan(self) -> VenueScan:
        if self._fail:
            raise ApiError("venue down")
        market = Market(
            id=f"{self.venue}:M1",
            venue=self.venue,
            event_id="E1",
            event_title="Event",
            question="Will it happen?",
            rules_text="Resolves Yes if it happens.",
            category="Politics",
            close_ts=datetime(2027, 1, 1, tzinfo=UTC),
            status="active",
            result=None,
            fee_rate=Fraction(0),
            outcome_label="Yes",
            exclusive_event=False,
            strike=None,
            underlying="",
        )
        ask = PriceLevel(Micros(400_000), MicroShares(10_000_000))
        snapshot = Snapshot(market.id, NOW, None, ask, None, None, None)
        return VenueScan(self.venue, [market], [snapshot])


async def test_scan_stores_markets_and_snapshots(tmp_path: Path) -> None:
    connection = connect(tmp_path / "db.duckdb")
    sources = [StaticSource(Venue.KALSHI), StaticSource(Venue.POLYMARKET)]
    summary = await run_scan(sources, connection, tmp_path / "snapshots")
    assert summary.markets_by_venue == {"kalshi": 1, "polymarket": 1}
    assert summary.failed_venues == []
    assert connection.execute("SELECT count(*) FROM markets").fetchone() == (2,)
    assert len(list((tmp_path / "snapshots").rglob("*.parquet"))) == 2


async def test_one_failing_venue_does_not_stop_the_other(tmp_path: Path) -> None:
    connection = connect(tmp_path / "db.duckdb")
    sources = [StaticSource(Venue.KALSHI, fail=True), StaticSource(Venue.POLYMARKET)]
    summary = await run_scan(sources, connection, tmp_path / "snapshots")
    assert summary.failed_venues == ["kalshi"]
    assert summary.markets_by_venue == {"polymarket": 1}


class FlakySource(StaticSource):
    """Raises an unexpected error on its first scan, then works."""

    def __init__(self) -> None:
        super().__init__(Venue.KALSHI)
        self.calls = 0

    async def scan(self) -> VenueScan:
        self.calls += 1
        if self.calls == 1:
            raise RuntimeError("something nobody anticipated")
        return await super().scan()


async def test_loop_survives_a_failed_scan(tmp_path: Path) -> None:
    async def no_sleep(seconds: float) -> None:
        pass

    connection = connect(tmp_path / "db.duckdb")
    source = FlakySource()
    await scan_forever(
        [source],
        connection,
        tmp_path / "snapshots",
        interval_seconds=300,
        max_scans=2,
        sleep=no_sleep,
    )
    assert source.calls == 2
    assert connection.execute("SELECT count(*) FROM markets").fetchall() == [(1,)]


async def test_loop_survives_a_failing_after_scan_step(tmp_path: Path) -> None:
    async def no_sleep(seconds: float) -> None:
        pass

    calls: list[int] = []

    async def failing_checks() -> None:
        calls.append(1)
        raise RuntimeError("check crashed")

    connection = connect(tmp_path / "db.duckdb")
    await scan_forever(
        [StaticSource(Venue.KALSHI)],
        connection,
        tmp_path / "snapshots",
        interval_seconds=300,
        after_scan=failing_checks,
        max_scans=2,
        sleep=no_sleep,
    )
    assert len(calls) == 2
