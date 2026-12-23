from dataclasses import replace
from datetime import UTC, datetime, timedelta
from fractions import Fraction
from pathlib import Path

import duckdb
import pytest

from marlowe.desk.trades import TradeStatus
from marlowe.links.pair_relation import PairRelation
from marlowe.market_data import Market, Venue
from marlowe.money import Micros, MicroShares, parse_dollars
from marlowe.pipeline import CheckRun, StructuralLinks, check_new_scans, refresh_labeled_links
from marlowe.store.db import connect
from marlowe.store.desk import load_trades
from marlowe.store.labeled_links import export_labeled_links
from marlowe.store.labels import Label
from marlowe.store.markets import upsert_markets
from marlowe.store.parquet import write_snapshots
from marlowe.store.violations import Ledger, record_scan_violations
from tests.checks.test_lp_groups import _snapshot
from tests.factories import make_market, make_rung
from tests.links.test_groups import candidate

SEEN = datetime(2026, 12, 21, tzinfo=UTC)


def test_refresh_rederives_only_changed_events(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    connection = connect(tmp_path / "db.duckdb")
    rungs = [make_rung(yards) for yards in (40_000, 50_000, 60_000)]
    upsert_markets(connection, rungs, SEEN)
    links = StructuralLinks()

    assert len(links.refresh(connection).links) == 3
    with caplog.at_level("INFO", logger="marlowe.pipeline"):
        assert len(links.refresh(connection).links) == 3
    assert "0 re-derived" in caplog.text

    # A rules change in the event re-derives its links, and breaks the template here.
    upsert_markets(connection, [replace(rungs[0], rules_text="Different rules.")], SEEN)
    assert len(links.refresh(connection).links) == 1  # only 60k -> 50k still verifies


def test_group_check_backfills_scans_the_pair_check_already_did(tmp_path: Path) -> None:
    connection = connect(tmp_path / "db.duckdb")
    # Fee-free, so the 1c gap of three 66c Nos stays positive after fees and is flagged.
    markets = [replace(candidate(name), fee_rate=Fraction(0)) for name in ("Ann", "Bea", "Cid")]
    upsert_markets(connection, markets, SEEN)
    snapshots_dir = tmp_path / "snapshots"
    quotes = [_snapshot(market, yes="0.40", no="0.66") for market in markets]
    write_snapshots(quotes, snapshots_dir, SEEN, source="kalshi")
    findings = StructuralLinks().refresh(connection)
    assert len(findings.groups) == 1

    # Pretend the pair check ran on this scan before group checks existed.
    record_scan_violations(
        connection,
        ledger=Ledger.PAIRS,
        scan_ts=SEEN,
        previous_scan_ts=None,
        checks=[],
        subjects_checked=0,
        buffer=Micros(0),
        min_size=MicroShares(0),
    )
    runs = check_new_scans(
        connection, snapshots_dir, findings, buffer=Micros(0), min_size=MicroShares(0)
    )
    assert runs[Ledger.PAIRS].scans_checked == 0
    assert runs[Ledger.GROUPS] == CheckRun(scans_checked=1, violations=1, flagged=1)

    again = check_new_scans(
        connection, snapshots_dir, findings, buffer=Micros(0), min_size=MicroShares(0)
    )
    assert all(run.scans_checked == 0 for run in again.values())
    assert connection.execute("SELECT subject FROM violations").fetchall() == [("group",)]


def test_hand_labeled_links_are_checked_and_rechecked_when_labels_change(
    tmp_path: Path,
) -> None:
    connection = connect(tmp_path / "db.duckdb")
    kalshi = make_market(id="kalshi:K", event_id="K", fee_rate=Fraction(0))
    poly = make_market(
        id="polymarket:P", venue=Venue.POLYMARKET, event_id="P", fee_rate=Fraction(0)
    )
    upsert_markets(connection, [kalshi, poly], SEEN)
    snapshots_dir = tmp_path / "snapshots"
    # Both markets price Yes at 40c and No at 55c: if they are equivalent, either bundle
    # (Yes on one, No on the other) costs 95c and pays $1.
    quotes = [_snapshot(market, yes="0.40", no="0.55") for market in (kalshi, poly)]
    write_snapshots(quotes, snapshots_dir, SEEN, source="kalshi")
    findings = StructuralLinks().refresh(connection)
    export = tmp_path / "labeled_links.parquet"

    def label(relation: PairRelation) -> Label:
        return Label(
            "kalshi:K", "polymarket:P", kalshi.rules_hash, poly.rules_hash, relation, "human", SEEN
        )

    def check() -> dict[Ledger, CheckRun]:
        labeled = refresh_labeled_links(connection, export)
        return check_new_scans(
            connection, snapshots_dir, findings, labeled, buffer=Micros(0), min_size=MicroShares(0)
        )

    export_labeled_links([label(PairRelation.EQUIVALENT)], export)
    assert check()[Ledger.LABELED] == CheckRun(scans_checked=1, violations=2, flagged=2)
    assert check()[Ledger.LABELED].scans_checked == 0  # nothing new, nothing redone

    # Taking the link back re-checks history without it and retires the stored links.
    export_labeled_links([label(PairRelation.NONE)], export)
    assert check()[Ledger.LABELED] == CheckRun(scans_checked=1, violations=0, flagged=0)
    assert connection.execute(
        "SELECT count(*) FROM violations WHERE subject = 'labeled_link'"
    ).fetchall() == [(0,)]
    assert connection.execute(
        "SELECT count(*) FROM links WHERE source = 'human' AND verified"
    ).fetchall() == [(0,)]


def _labeled_pair(tmp_path: Path) -> tuple[duckdb.DuckDBPyConnection, list[Market], Path]:
    connection = connect(tmp_path / "db.duckdb")
    kalshi = make_market(id="kalshi:K", event_id="K", fee_rate=Fraction(0))
    poly = make_market(
        id="polymarket:P", venue=Venue.POLYMARKET, event_id="P", fee_rate=Fraction(0)
    )
    upsert_markets(connection, [kalshi, poly], SEEN)
    export = tmp_path / "labeled_links.parquet"
    label = Label(
        kalshi.id,
        poly.id,
        kalshi.rules_hash,
        poly.rules_hash,
        PairRelation.A_IMPLIES_B,
        "human",
        SEEN,
    )
    export_labeled_links([label], export)
    return connection, [kalshi, poly], export


def _run_scan(
    connection: duckdb.DuckDBPyConnection,
    markets: list[Market],
    export: Path,
    snapshots_dir: Path,
    at: datetime,
    *,
    poly_yes: str,
    kalshi_no: str,
) -> None:
    kalshi, poly = markets
    quotes = [_snapshot(kalshi, yes="0.50", no=kalshi_no), _snapshot(poly, yes=poly_yes, no="0.60")]
    write_snapshots(quotes, snapshots_dir, at, source="kalshi")
    check_new_scans(
        connection,
        snapshots_dir,
        StructuralLinks().refresh(connection),
        refresh_labeled_links(connection, export),
        buffer=parse_dollars("0.01"),
        min_size=MicroShares(0),
    )


def test_paper_desk_enters_one_scan_late_at_that_scans_prices(tmp_path: Path) -> None:
    connection, markets, export = _labeled_pair(tmp_path)
    snapshots = tmp_path / "snapshots"
    # K implies P: buy P Yes and K No. Scan 1: 40c + 50c = 90c, 10c of edge.
    _run_scan(connection, markets, export, snapshots, SEEN, poly_yes="0.40", kalshi_no="0.50")
    assert load_trades(connection) == []  # detected, but nobody can trade before the next scan

    # Scan 2: the gap has narrowed to 4c. The desk pays scan 2's prices, not scan 1's.
    later = SEEN + timedelta(minutes=5)
    _run_scan(connection, markets, export, snapshots, later, poly_yes="0.44", kalshi_no="0.52")
    (trade,) = load_trades(connection)
    assert trade.status is TradeStatus.OPEN
    assert (trade.detection.detected_ts, trade.entry_ts) == (SEEN, later)
    assert [leg.price for leg in trade.legs] == [520_000, 440_000]
    assert trade.guaranteed_profit == 4_000_000  # 4c a share on 100 shares


def test_paper_desk_records_a_gap_closed_by_the_next_scan_as_gone(tmp_path: Path) -> None:
    connection, markets, export = _labeled_pair(tmp_path)
    snapshots = tmp_path / "snapshots"
    _run_scan(connection, markets, export, snapshots, SEEN, poly_yes="0.40", kalshi_no="0.50")
    later = SEEN + timedelta(minutes=5)
    _run_scan(connection, markets, export, snapshots, later, poly_yes="0.49", kalshi_no="0.52")
    (trade,) = load_trades(connection)
    assert trade.status is TradeStatus.GONE
    assert trade.legs == ()
