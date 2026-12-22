from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from fractions import Fraction

import duckdb

from marlowe.market_data import Market, Strike, StrikeType, Venue
from marlowe.store.markets import load_markets, upsert_markets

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
