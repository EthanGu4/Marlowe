from datetime import UTC, datetime, timedelta

import duckdb

from marlowe.checks.pairs import Leg, Outcome, PairCheck
from marlowe.money import Micros, MicroShares
from marlowe.store.violations import Ledger, checked_scan_times, record_scan_violations

T0 = datetime(2026, 12, 21, 12, tzinfo=UTC)
STEP = timedelta(minutes=5)
BUFFER, MIN_SIZE = Micros(10_000), MicroShares(1_000_000)


def _check(link_id: str, gross: int, size: int = 10_000_000) -> PairCheck:
    leg = Leg(
        "kalshi:A",
        Outcome.NO,
        Micros(400_000),
        MicroShares(size),
        MicroShares(size),
        Micros(0),
        Micros(0),
    )
    net = gross * size // 1_000_000
    return PairCheck(
        link_id, (leg, leg), MicroShares(size), Micros(size), Micros(gross), Micros(net)
    )


def _record(
    connection: duckdb.DuckDBPyConnection,
    scan: datetime,
    previous: datetime | None,
    checks: list[PairCheck],
) -> int:
    return record_scan_violations(
        connection,
        ledger=Ledger.PAIRS,
        scan_ts=scan,
        previous_scan_ts=previous,
        checks=checks,
        subjects_checked=10,
        buffer=BUFFER,
        min_size=MIN_SIZE,
    )


def _episodes(connection: duckdb.DuckDBPyConnection) -> list[tuple[object, ...]]:
    return connection.execute(
        "SELECT link_id, first_seen_ts, last_seen_ts, scans_seen, max_gross_edge_per_share, "
        "flagged_scans FROM violations ORDER BY link_id, first_seen_ts"
    ).fetchall()


def test_consecutive_scans_extend_one_episode(connection: duckdb.DuckDBPyConnection) -> None:
    _record(connection, T0, None, [_check("L1", 20_000)])
    _record(connection, T0 + STEP, T0, [_check("L1", 50_000)])
    [(link, first, last, scans, max_gross, flagged)] = _episodes(connection)
    assert (link, scans, max_gross, flagged) == ("L1", 2, 50_000, 2)
    assert last - first == STEP


def test_a_scan_without_the_violation_ends_the_episode(
    connection: duckdb.DuckDBPyConnection,
) -> None:
    _record(connection, T0, None, [_check("L1", 20_000)])
    _record(connection, T0 + STEP, T0, [])
    _record(connection, T0 + 2 * STEP, T0 + STEP, [_check("L1", 20_000)])
    assert [row[3] for row in _episodes(connection)] == [1, 1]  # two separate episodes


def test_small_edges_are_recorded_but_not_flagged(
    connection: duckdb.DuckDBPyConnection,
) -> None:
    flagged = _record(connection, T0, None, [_check("L1", 5_000), _check("L2", 30_000)])
    assert flagged == 1
    assert [row[5] for row in _episodes(connection)] == [0, 1]


def test_checked_scans_are_remembered(connection: duckdb.DuckDBPyConnection) -> None:
    _record(connection, T0, None, [])
    assert checked_scan_times(connection, Ledger.PAIRS) == {T0}


def test_pair_and_group_ledgers_are_kept_apart(connection: duckdb.DuckDBPyConnection) -> None:
    _record(connection, T0, None, [_check("X", 20_000)])
    assert checked_scan_times(connection, Ledger.GROUPS) == set()  # groups still backfill T0

    for ledger in (Ledger.GROUPS, Ledger.PAIRS):
        record_scan_violations(
            connection,
            ledger=ledger,
            scan_ts=T0 + STEP,
            previous_scan_ts=T0,
            checks=[_check("X", 30_000)],
            subjects_checked=1,
            buffer=BUFFER,
            min_size=MIN_SIZE,
        )
    rows = connection.execute(
        "SELECT subject, scans_seen FROM violations ORDER BY subject"
    ).fetchall()
    # The pair episode continues from T0; the group one starts fresh at T0 + STEP.
    assert rows == [("group", 1), ("link", 2)]
