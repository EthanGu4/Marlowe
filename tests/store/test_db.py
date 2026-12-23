from datetime import UTC, datetime
from pathlib import Path

import duckdb
import pytest

from marlowe.store.db import RESEARCH_SCHEMA, SCHEMA_VERSION, connect, connect_research, migrate
from marlowe.store.markets import upsert_markets
from tests.factories import make_market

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


def test_migrate_records_version_once(connection: duckdb.DuckDBPyConnection) -> None:
    migrate(connection)
    rows = connection.execute("SELECT version FROM schema_version").fetchall()
    assert rows == [(SCHEMA_VERSION,)]


def test_migrate_refuses_unknown_version(connection: duckdb.DuckDBPyConnection) -> None:
    connection.execute("INSERT INTO schema_version VALUES (99, current_timestamp)")
    with pytest.raises(RuntimeError, match="version 99"):
        migrate(connection)


def test_migrates_a_version_1_database_and_keeps_its_rows(tmp_path: Path) -> None:
    path = tmp_path / "old.duckdb"
    old = duckdb.connect(str(path))
    old.execute(VERSION_1_MARKETS)
    old.close()

    connection = connect(path)
    versions = connection.execute("SELECT version FROM schema_version ORDER BY 1").fetchall()
    assert versions == [(1,), (2,), (3,), (4,), (5,)]
    rows = connection.execute(
        "SELECT id, outcome_label, exclusive_event, strike_type FROM markets"
    ).fetchall()
    assert rows == [("kalshi:OLD", "", False, None)]
    # New code can write to the migrated table, whose new columns sit at the end.
    assert upsert_markets(connection, [make_market()], datetime(2026, 12, 21, tzinfo=UTC)) == 1


def test_reopening_an_existing_database_leaves_it_writable(tmp_path: Path) -> None:
    # Regression: the scanner crashed on restart because migrate() left a query half-read
    # on an existing database, and DuckDB then refused the first market upsert.
    connect(tmp_path / "db.duckdb").close()
    reopened = connect(tmp_path / "db.duckdb")
    assert upsert_markets(reopened, [make_market()], datetime(2026, 12, 21, tzinfo=UTC)) == 1


def test_research_database_gets_its_own_tables(tmp_path: Path) -> None:
    research = connect_research(tmp_path / "research.duckdb")
    tables = {row[0] for row in research.execute("SHOW TABLES").fetchall()}
    assert {"candidates", "labels", "llm_batches", "llm_judgements"} <= tables
    assert "markets" not in tables
    [(version,)] = research.execute("SELECT max(version) FROM schema_version").fetchall()
    assert version == RESEARCH_SCHEMA.version


def test_reopening_the_research_database_keeps_its_version(tmp_path: Path) -> None:
    path = tmp_path / "research.duckdb"
    connect_research(path).close()
    research = connect_research(path)
    [(count,)] = research.execute("SELECT count(*) FROM schema_version").fetchall()
    assert count == 1


def test_version_3_violations_are_marked_as_pair_violations(tmp_path: Path) -> None:
    path = tmp_path / "v3.duckdb"
    connection = connect(path)
    # Roll the fresh database back to the version-3 shape the scanner has been writing.
    connection.execute("ALTER TABLE violations DROP COLUMN first_flagged_ts")
    connection.execute("ALTER TABLE violations DROP COLUMN subject")
    connection.execute("UPDATE schema_version SET version = 3")
    connection.execute(
        "INSERT INTO violations VALUES "
        "('L@1', 'L', '2026-12-22', '2026-12-22', 1, 5000, -100, -1, 10, 0)"
    )
    connection.close()

    upgraded = connect(path)
    assert upgraded.execute("SELECT subject, first_flagged_ts FROM violations").fetchall() == [
        ("link", None)
    ]
