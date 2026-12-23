"""DuckDB connections and schema migration, for Marlowe's two databases.

- ``marlowe.duckdb`` (``schema.sql``): markets, structural links and violations. Only the
  scanner writes it, and it holds it open all day.
- ``research.duckdb`` (``research.sql``): candidate pairs, hand labels and LLM judgements.
  Written by the research commands, which read markets from the scanner's Parquet export, so
  both can run at once (DuckDB allows one writing process per database file).

Each schema file always describes its latest version and creates any missing table. A database
made by older code is brought up to date by the schema's migration steps, each keyed by the
version it upgrades from.
"""

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path

import duckdb

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Schema:
    """One database's schema file, its current version and the steps up from older ones."""

    resource: str
    version: int
    migrations: Mapping[int, Sequence[str]]


SCHEMA_VERSION = 5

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
    # 3 -> 4: link groups. Their tables come from schema.sql; violations learn their subject.
    3: ["ALTER TABLE violations ADD COLUMN IF NOT EXISTS subject VARCHAR DEFAULT 'link'"],
    # 4 -> 5: when an episode first cleared the buffer, so the paper desk can enter after it.
    4: ["ALTER TABLE violations ADD COLUMN IF NOT EXISTS first_flagged_ts TIMESTAMP"],
}

MARKET_SCHEMA = Schema("schema.sql", SCHEMA_VERSION, MIGRATIONS)
RESEARCH_SCHEMA = Schema("research.sql", 1, {})


def connect(database_path: Path, schema: Schema = MARKET_SCHEMA) -> duckdb.DuckDBPyConnection:
    """Open a database, creating its folder if needed, and bring its schema up to date."""
    database_path.parent.mkdir(parents=True, exist_ok=True)
    connection = duckdb.connect(str(database_path))
    migrate(connection, schema)
    return connection


def connect_research(database_path: Path) -> duckdb.DuckDBPyConnection:
    """Open the research database (candidates, labels, LLM judgements)."""
    return connect(database_path, RESEARCH_SCHEMA)


def _record_version(connection: duckdb.DuckDBPyConnection, version: int) -> None:
    connection.execute(
        "INSERT INTO schema_version VALUES (?, current_timestamp AT TIME ZONE 'UTC')", [version]
    )


def migrate(connection: duckdb.DuckDBPyConnection, schema: Schema = MARKET_SCHEMA) -> None:
    """Create any missing tables, then upgrade an older database one version at a time."""
    statements = files("marlowe.store").joinpath(schema.resource).read_text(encoding="utf-8")
    connection.execute("BEGIN TRANSACTION")
    try:
        connection.execute(statements)
        # fetchall, not fetchone: DuckDB refuses new work while a result is half-read.
        [(current,)] = connection.execute("SELECT max(version) FROM schema_version").fetchall()
        if current is None:
            _record_version(connection, schema.version)
            logger.info("Initialised %s at version %d", schema.resource, schema.version)
        elif current > schema.version:
            raise RuntimeError(
                f"database is at {schema.resource} version {current}, "
                f"newer than this code ({schema.version})"
            )
        while current is not None and current < schema.version:
            for statement in schema.migrations[current]:
                connection.execute(statement)
            current += 1
            _record_version(connection, current)
            logger.info("Migrated %s to version %d", schema.resource, current)
        connection.execute("COMMIT")
    except Exception:
        connection.execute("ROLLBACK")
        raise
