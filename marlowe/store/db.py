"""DuckDB connection and schema migration.

The schema lives in ``schema.sql``, which always describes the latest version and creates
any missing table. A database made by older code is brought up to date by the steps in
``MIGRATIONS``, each keyed by the version it upgrades from.
"""

import logging
from importlib.resources import files
from pathlib import Path

import duckdb

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 3

MIGRATIONS: dict[int, list[str]] = {
    # 1 -> 2: market structure for structural links (ladders and exclusive events).
    1: [
        "ALTER TABLE markets ADD COLUMN IF NOT EXISTS outcome_label VARCHAR DEFAULT ''",
        "ALTER TABLE markets ADD COLUMN IF NOT EXISTS exclusive_event BOOLEAN DEFAULT false",
        "ALTER TABLE markets ADD COLUMN IF NOT EXISTS strike_type VARCHAR",
        "ALTER TABLE markets ADD COLUMN IF NOT EXISTS floor_strike DOUBLE",
        "ALTER TABLE markets ADD COLUMN IF NOT EXISTS cap_strike DOUBLE",
    ],
    # 2 -> 3: the underlying of ladder markets, so rungs of different players never mix.
    2: ["ALTER TABLE markets ADD COLUMN IF NOT EXISTS underlying VARCHAR DEFAULT ''"],
}


def connect(database_path: Path) -> duckdb.DuckDBPyConnection:
    """Open the database, creating its folder if needed, and bring the schema up to date."""
    database_path.parent.mkdir(parents=True, exist_ok=True)
    connection = duckdb.connect(str(database_path))
    migrate(connection)
    return connection


def _record_version(connection: duckdb.DuckDBPyConnection, version: int) -> None:
    connection.execute(
        "INSERT INTO schema_version VALUES (?, current_timestamp AT TIME ZONE 'UTC')", [version]
    )


def migrate(connection: duckdb.DuckDBPyConnection) -> None:
    """Create any missing tables, then upgrade an older database one version at a time."""
    schema = files("marlowe.store").joinpath("schema.sql").read_text(encoding="utf-8")
    connection.execute("BEGIN TRANSACTION")
    try:
        connection.execute(schema)
        # fetchall, not fetchone: DuckDB refuses new work while a result is half-read.
        [(current,)] = connection.execute("SELECT max(version) FROM schema_version").fetchall()
        if current is None:
            _record_version(connection, SCHEMA_VERSION)
            logger.info("Initialised database schema at version %d", SCHEMA_VERSION)
        elif current > SCHEMA_VERSION:
            raise RuntimeError(
                f"database is at schema version {current}, newer than this code ({SCHEMA_VERSION})"
            )
        while current is not None and current < SCHEMA_VERSION:
            for statement in MIGRATIONS[current]:
                connection.execute(statement)
            current += 1
            _record_version(connection, current)
            logger.info("Migrated database schema to version %d", current)
        connection.execute("COMMIT")
    except Exception:
        connection.execute("ROLLBACK")
        raise
