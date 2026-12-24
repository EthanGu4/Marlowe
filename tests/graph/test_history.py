from datetime import UTC, datetime
from pathlib import Path

import polars as pl
import pytest

from marlowe.graph.build import MarketGraph
from marlowe.graph.constraints import graph_constraints
from marlowe.graph.history import unpriced_scans, update_fair_prices
from marlowe.market_data import PriceLevel, Snapshot
from marlowe.money import parse_dollars, parse_shares
from marlowe.store.parquet import write_snapshots
from tests.graph.helpers import implies

EARLY = datetime(2026, 12, 24, 1, 0, tzinfo=UTC)
LATE = datetime(2026, 12, 24, 1, 5, tzinfo=UTC)
GRAPH = MarketGraph(
    frozenset({"kalshi:TITLE", "kalshi:FINAL"}),
    graph_constraints([implies("kalshi:TITLE", "kalshi:FINAL")], []),
)


def _quote(market_id: str, ts: datetime, bid: str, ask: str) -> Snapshot:
    def level(price: str) -> PriceLevel:
        return PriceLevel(parse_dollars(price), parse_shares("10"))

    return Snapshot(market_id, ts, level(bid), level(ask), None, None, None)


def _scan(
    snapshots_dir: Path, ts: datetime, title: tuple[str, str], final: tuple[str, str]
) -> None:
    write_snapshots(
        [_quote("kalshi:TITLE", ts, *title), _quote("kalshi:FINAL", ts, *final)],
        snapshots_dir,
        ts,
        source="kalshi",
    )


def test_each_scan_is_priced_from_its_own_quotes_only(tmp_path: Path) -> None:
    snapshots, fair = tmp_path / "snapshots", tmp_path / "fair"
    _scan(snapshots, EARLY, ("0.30", "0.30"), ("0.25", "0.25"))  # breaks title -> final
    _scan(snapshots, LATE, ("0.20", "0.20"), ("0.25", "0.25"))  # coherent
    assert update_fair_prices(GRAPH, snapshots, fair, limit=None) == 2
    frame = pl.read_parquet(sorted(fair.glob("date=*/*.parquet"))).sort("scan_ts", "market_id")
    early, late = (
        frame.filter(pl.col("scan_ts") == EARLY.replace(tzinfo=None)),
        frame.filter(pl.col("scan_ts") == LATE.replace(tzinfo=None)),
    )
    assert early["component_incoherence"][0] > 0
    assert late["component_incoherence"][0] == 0
    # The later, coherent scan must not leak into the earlier one, or the other way round.
    assert late.filter(pl.col("market_id") == "kalshi:TITLE")["fair"][0] == pytest.approx(
        0.20, abs=1e-4
    )


def test_newest_scans_go_first_and_priced_scans_are_not_redone(tmp_path: Path) -> None:
    snapshots, fair = tmp_path / "snapshots", tmp_path / "fair"
    _scan(snapshots, EARLY, ("0.20", "0.20"), ("0.25", "0.25"))
    _scan(snapshots, LATE, ("0.20", "0.20"), ("0.25", "0.25"))
    assert update_fair_prices(GRAPH, snapshots, fair, limit=1) == 1
    assert list(unpriced_scans(snapshots, fair)) == [EARLY]
    assert update_fair_prices(GRAPH, snapshots, fair, limit=None) == 1
    assert update_fair_prices(GRAPH, snapshots, fair, limit=None) == 0
