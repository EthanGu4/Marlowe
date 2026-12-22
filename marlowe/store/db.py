"""DuckDB connection, schema migration and the markets table.

The schema lives in ``schema.sql``, which always describes the latest version and creates
any missing table. A database made by older code is brought up to date by the steps in
``MIGRATIONS``, each keyed by the version it upgrades from.
"""

import logging
from collections.abc import Iterable
from datetime import datetime
from decimal import Decimal
from fractions import Fraction
from importlib.resources import files
from pathlib import Path

import duckdb
import polars as pl

from marlowe.clock import to_storage
from marlowe.market_data import Market

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 2

MIGRATIONS: dict[int, list[str]] = {
    # 1 -> 2: market structure for structural links (ladders and exclusive events).
    1: [
        "ALTER TABLE markets ADD COLUMN IF NOT EXISTS outcome_label VARCHAR DEFAULT ''",
        "ALTER TABLE markets ADD COLUMN IF NOT EXISTS exclusive_event BOOLEAN DEFAULT false",
        "ALTER TABLE markets ADD COLUMN IF NOT EXISTS strike_type VARCHAR",
        "ALTER TABLE markets ADD COLUMN IF NOT EXISTS floor_strike DOUBLE",
        "ALTER TABLE markets ADD COLUMN IF NOT EXISTS cap_strike DOUBLE",
    ],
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


def _decimal_text(value: Fraction) -> str:
    """Six-decimal text for a fee rate, so DuckDB parses it into DECIMAL without float error."""
    decimal = Decimal(value.numerator) / Decimal(value.denominator)
    return str(decimal.quantize(Decimal("0.000001")))


def upsert_markets(
    connection: duckdb.DuckDBPyConnection, markets: Iterable[Market], seen_ts: datetime
) -> int:
    """Insert new markets and refresh existing ones; return how many rows were written.

    ``first_seen_ts`` is set only on insert, so it records when Marlowe first saw a listing.
    """
    stored_ts = to_storage(seen_ts)
    frame = pl.DataFrame(
        [
            {
                "id": market.id,
                "venue": str(market.venue),
                "event_id": market.event_id,
                "event_title": market.event_title,
                "question": market.question,
                "rules_text": market.rules_text,
                "rules_hash": market.rules_hash,
                "category": market.category,
                "close_ts": to_storage(market.close_ts),
                "status": market.status,
                "result": market.result,
                "fee_rate": _decimal_text(market.fee_rate),
                "outcome_label": market.outcome_label,
                "exclusive_event": market.exclusive_event,
                "strike_type": str(market.strike.type) if market.strike else None,
                "floor_strike": market.strike.floor if market.strike else None,
                "cap_strike": market.strike.cap if market.strike else None,
            }
            for market in markets
        ],
        schema={
            "id": pl.String,
            "venue": pl.String,
            "event_id": pl.String,
            "event_title": pl.String,
            "question": pl.String,
            "rules_text": pl.String,
            "rules_hash": pl.String,
            "category": pl.String,
            "close_ts": pl.Datetime("us"),
            "status": pl.String,
            "result": pl.String,
            "fee_rate": pl.String,
            "outcome_label": pl.String,
            "exclusive_event": pl.Boolean,
            "strike_type": pl.String,
            "floor_strike": pl.Float64,
            "cap_strike": pl.Float64,
        },
    )
    if frame.is_empty():
        return 0
    connection.register("incoming_markets", frame.to_arrow())
    try:
        connection.execute(
            """
            INSERT INTO markets (
                id, venue, event_id, event_title, question, rules_text, rules_hash, category,
                close_ts, status, result, fee_rate, first_seen_ts, updated_ts,
                outcome_label, exclusive_event, strike_type, floor_strike, cap_strike
            )
            SELECT id, venue, event_id, event_title, question, rules_text, rules_hash, category,
                   close_ts, status, result, CAST(fee_rate AS DECIMAL(12, 6)), ?, ?,
                   outcome_label, exclusive_event, strike_type, floor_strike, cap_strike
            FROM incoming_markets
            ON CONFLICT (id) DO UPDATE SET
                event_title = excluded.event_title,
                question = excluded.question,
                rules_text = excluded.rules_text,
                rules_hash = excluded.rules_hash,
                category = excluded.category,
                close_ts = excluded.close_ts,
                status = excluded.status,
                result = excluded.result,
                fee_rate = excluded.fee_rate,
                updated_ts = excluded.updated_ts,
                outcome_label = excluded.outcome_label,
                exclusive_event = excluded.exclusive_event,
                strike_type = excluded.strike_type,
                floor_strike = excluded.floor_strike,
                cap_strike = excluded.cap_strike
            """,
            [stored_ts, stored_ts],
        )
    finally:
        connection.unregister("incoming_markets")
    return frame.height
