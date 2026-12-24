from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

import duckdb
import pytest

from marlowe.clock import utc_now
from marlowe.market_data import Market, Strike, StrikeType, Venue
from marlowe.store.markets import (
    export_markets,
    load_markets,
    read_market_events,
    read_market_export,
    record_results,
    upsert_markets,
)
from tests.factories import make_market, make_rung

SEEN = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)

MARKET = Market(
    id="kalshi:KXNBA-27-ATL",
    venue=Venue.KALSHI,
    event_id="KXNBA-27",
    event_title="2027 Pro Basketball Champion",
    question="Atlanta",
    rules_text="If Atlanta wins the 2027 Pro Basketball Finals, then the market resolves to Yes.",
    category="Sports",
    close_ts=datetime(2027, 6, 30, tzinfo=UTC),
    status="active",
    result=None,
    fee_rate=Fraction(1, 2),
    outcome_label="Atlanta",
    exclusive_event=True,
    strike=None,
    underlying="",
)


def test_upsert_inserts_market_with_exact_fee_rate(connection: duckdb.DuckDBPyConnection) -> None:
    assert upsert_markets(connection, [MARKET], SEEN) == 1
    row = connection.execute(
        "SELECT fee_rate, close_ts, rules_hash, first_seen_ts FROM markets"
    ).fetchone()
    assert row == (
        Decimal("0.5"),
        datetime(2027, 6, 30),  # noqa: DTZ001 - stored as naive UTC by design
        MARKET.rules_hash,
        datetime(2026, 12, 21, 12),  # noqa: DTZ001
    )


def test_upsert_updates_but_keeps_first_seen(connection: duckdb.DuckDBPyConnection) -> None:
    upsert_markets(connection, [MARKET], SEEN)
    later = SEEN + timedelta(minutes=5)
    upsert_markets(connection, [replace(MARKET, status="finalized", result="yes")], later)
    row = connection.execute("SELECT status, result, first_seen_ts, updated_ts FROM markets")
    assert row.fetchone() == (
        "finalized",
        "yes",
        datetime(2026, 12, 21, 12),  # noqa: DTZ001
        datetime(2026, 12, 21, 12, 5),  # noqa: DTZ001
    )


def test_upsert_of_nothing_writes_nothing(connection: duckdb.DuckDBPyConnection) -> None:
    assert upsert_markets(connection, [], SEEN) == 0


def test_upsert_stores_strike(connection: duckdb.DuckDBPyConnection) -> None:
    ladder = replace(MARKET, strike=Strike(StrikeType.GREATER, 49999.5, None))
    upsert_markets(connection, [ladder], SEEN)
    row = connection.execute("SELECT strike_type, floor_strike, cap_strike FROM markets")
    assert row.fetchone() == ("greater", 49999.5, None)


def test_load_active_markets_round_trips(connection: duckdb.DuckDBPyConnection) -> None:
    ladder = replace(MARKET, id="kalshi:LADDER", strike=Strike(StrikeType.GREATER, 49999.5, None))
    closed = replace(MARKET, id="kalshi:CLOSED", status="finalized")
    upsert_markets(connection, [MARKET, ladder, closed], SEEN)
    assert load_markets(connection, active_only=True) == [MARKET, ladder]
    assert len(load_markets(connection, active_only=False)) == 3


def test_market_export_round_trips(connection: duckdb.DuckDBPyConnection, tmp_path: Path) -> None:
    rung = make_rung(50_000)
    closed = make_market(id="kalshi:OLD", status="finalized", result="yes")
    upsert_markets(connection, [rung, closed], utc_now())
    path = tmp_path / "markets.parquet"

    assert export_markets(connection, path)

    assert read_market_export(path, active_only=False) == [closed, rung]  # sorted by id
    assert read_market_export(path, active_only=True) == [rung]
    assert not path.with_name("markets.parquet.partial").exists()


def test_market_export_replaces_the_previous_file(
    connection: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    path = tmp_path / "markets.parquet"
    upsert_markets(connection, [make_market(id="kalshi:A")], utc_now())
    export_markets(connection, path)
    upsert_markets(connection, [make_market(id="kalshi:B")], utc_now())
    export_markets(connection, path)
    assert [market.id for market in read_market_export(path, active_only=False)] == [
        "kalshi:A",
        "kalshi:B",
    ]


def test_reading_a_missing_export_explains_where_it_comes_from(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError, match="marlowe scan"):
        read_market_export(tmp_path / "markets.parquet", active_only=True)


def test_a_stored_result_survives_later_scans(connection: duckdb.DuckDBPyConnection) -> None:
    upsert_markets(connection, [make_market()], utc_now())
    assert record_results(connection, {"kalshi:M": "yes"}) == 1
    upsert_markets(connection, [make_market()], utc_now())  # the open-market scan carries no result
    [market] = load_markets(connection, active_only=False)
    assert market.result == "yes"


def test_market_events_list_only_open_markets(
    connection: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    upsert_markets(
        connection,
        [
            make_market(id="kalshi:OPEN", event_id="E"),
            make_market(id="kalshi:SHUT", event_id="E", status="closed"),
        ],
        utc_now(),
    )
    export_markets(connection, tmp_path / "markets.parquet")
    assert read_market_events(tmp_path / "markets.parquet") == {"kalshi:OPEN": "kalshi:E"}
    assert read_market_events(tmp_path / "missing.parquet") == {}
