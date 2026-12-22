from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

import duckdb
import pytest

from marlowe.market_data import Market, Strike, StrikeType, Venue
from marlowe.store.db import SCHEMA_VERSION, connect, migrate, upsert_markets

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
)


@pytest.fixture
def connection(tmp_path: Path) -> duckdb.DuckDBPyConnection:
    return connect(tmp_path / "test.duckdb")


def test_migrate_records_version_once(connection: duckdb.DuckDBPyConnection) -> None:
    migrate(connection)
    rows = connection.execute("SELECT version FROM schema_version").fetchall()
    assert rows == [(SCHEMA_VERSION,)]


def test_migrate_refuses_unknown_version(connection: duckdb.DuckDBPyConnection) -> None:
    connection.execute("INSERT INTO schema_version VALUES (99, current_timestamp)")
    with pytest.raises(RuntimeError, match="version 99"):
        migrate(connection)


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


VERSION_1_MARKETS = """
CREATE TABLE schema_version (version INTEGER PRIMARY KEY, applied_ts TIMESTAMP NOT NULL);
INSERT INTO schema_version VALUES (1, '2026-12-21 00:00:00');
CREATE TABLE markets (
    id VARCHAR PRIMARY KEY, venue VARCHAR NOT NULL, event_id VARCHAR NOT NULL,
    event_title VARCHAR NOT NULL, question VARCHAR NOT NULL, rules_text VARCHAR NOT NULL,
    rules_hash VARCHAR NOT NULL, category VARCHAR NOT NULL, close_ts TIMESTAMP NOT NULL,
    status VARCHAR NOT NULL, result VARCHAR, fee_rate DECIMAL(12, 6) NOT NULL,
    first_seen_ts TIMESTAMP NOT NULL, updated_ts TIMESTAMP NOT NULL
);
INSERT INTO markets VALUES ('kalshi:OLD', 'kalshi', 'E', 'Event', 'Q', 'R', 'h', 'Sports',
    '2027-01-01', 'active', NULL, 1, '2026-12-21', '2026-12-21');
"""


def test_migrates_a_version_1_database_and_keeps_its_rows(tmp_path: Path) -> None:
    path = tmp_path / "old.duckdb"
    old = duckdb.connect(str(path))
    old.execute(VERSION_1_MARKETS)
    old.close()

    connection = connect(path)
    versions = connection.execute("SELECT version FROM schema_version ORDER BY 1").fetchall()
    assert versions == [(1,), (2,)]
    rows = connection.execute(
        "SELECT id, outcome_label, exclusive_event, strike_type FROM markets"
    ).fetchall()
    assert rows == [("kalshi:OLD", "", False, None)]
    # New code can write to the migrated table, whose new columns sit at the end.
    assert upsert_markets(connection, [MARKET], SEEN) == 1


def test_upsert_stores_strike(connection: duckdb.DuckDBPyConnection) -> None:
    ladder = replace(MARKET, strike=Strike(StrikeType.GREATER, 49999.5, None))
    upsert_markets(connection, [ladder], SEEN)
    row = connection.execute("SELECT strike_type, floor_strike, cap_strike FROM markets")
    assert row.fetchone() == ("greater", 49999.5, None)


def test_reopening_an_existing_database_leaves_it_writable(tmp_path: Path) -> None:
    # Regression: the scanner crashed on restart because migrate() left a query half-read
    # on an existing database, and DuckDB then refused the first market upsert.
    connect(tmp_path / "db.duckdb").close()
    reopened = connect(tmp_path / "db.duckdb")
    assert upsert_markets(reopened, [MARKET], SEEN) == 1
