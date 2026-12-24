"""The markets table: write each scan's markets, read them back for linking.

After each scan the table is also exported to one Parquet file. DuckDB lets only one process
write a database, and the scanner holds ``marlowe.duckdb`` open all day; tools that only need
markets (embedding, candidate search, labeling) read the export instead, so they never have to
stop the scanner.
"""

from collections.abc import Iterable, Mapping
from datetime import datetime
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

import duckdb
import polars as pl

from marlowe.clock import from_storage, to_storage
from marlowe.market_data import Market, Strike, StrikeType, Venue
from marlowe.store.parquet_export import export_query, sql_text


def _decimal_text(value: Fraction) -> str:
    """Six-decimal text for a fee rate, so DuckDB parses it into DECIMAL without float error."""
    decimal = Decimal(value.numerator) / Decimal(value.denominator)
    return str(decimal.quantize(Decimal("0.000001")))


MARKET_SCHEMA: dict[str, pl.DataType] = {
    "id": pl.String(),
    "venue": pl.String(),
    "event_id": pl.String(),
    "event_title": pl.String(),
    "question": pl.String(),
    "rules_text": pl.String(),
    "rules_hash": pl.String(),
    "category": pl.String(),
    "close_ts": pl.Datetime("us"),
    "status": pl.String(),
    "result": pl.String(),
    "fee_rate": pl.String(),
    "outcome_label": pl.String(),
    "exclusive_event": pl.Boolean(),
    "strike_type": pl.String(),
    "floor_strike": pl.Float64(),
    "cap_strike": pl.Float64(),
    "underlying": pl.String(),
}


def market_frame(markets: Iterable[Market]) -> pl.DataFrame:
    """Markets as rows with the markets table's columns (fee rate as exact decimal text)."""
    return pl.DataFrame(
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
                "underlying": market.underlying,
            }
            for market in markets
        ],
        schema=MARKET_SCHEMA,
    )


def upsert_markets(
    connection: duckdb.DuckDBPyConnection, markets: Iterable[Market], seen_ts: datetime
) -> int:
    """Insert new markets and refresh existing ones; return how many rows were written.

    ``first_seen_ts`` is set only on insert, so it records when Marlowe first saw a listing.
    """
    stored_ts = to_storage(seen_ts)
    frame = market_frame(markets)
    if frame.is_empty():
        return 0
    connection.register("incoming_markets", frame.to_arrow())
    try:
        connection.execute(
            """
            INSERT INTO markets (
                id, venue, event_id, event_title, question, rules_text, rules_hash, category,
                close_ts, status, result, fee_rate, first_seen_ts, updated_ts,
                outcome_label, exclusive_event, strike_type, floor_strike, cap_strike,
                underlying
            )
            SELECT id, venue, event_id, event_title, question, rules_text, rules_hash, category,
                   close_ts, status, result, CAST(fee_rate AS DECIMAL(12, 6)), ?, ?,
                   outcome_label, exclusive_event, strike_type, floor_strike, cap_strike,
                   underlying
            FROM incoming_markets
            ON CONFLICT (id) DO UPDATE SET
                event_title = excluded.event_title,
                question = excluded.question,
                rules_text = excluded.rules_text,
                rules_hash = excluded.rules_hash,
                category = excluded.category,
                close_ts = excluded.close_ts,
                status = excluded.status,
                -- A result never goes away: the open-market scan carries none for markets
                -- it still lists, and results arrive from marlowe.ingest.results.
                result = coalesce(excluded.result, markets.result),
                fee_rate = excluded.fee_rate,
                updated_ts = excluded.updated_ts,
                outcome_label = excluded.outcome_label,
                exclusive_event = excluded.exclusive_event,
                strike_type = excluded.strike_type,
                floor_strike = excluded.floor_strike,
                cap_strike = excluded.cap_strike,
                underlying = excluded.underlying
            """,
            [stored_ts, stored_ts],
        )
    finally:
        connection.unregister("incoming_markets")
    return frame.height


def _strike(strike_type: str | None, floor: float | None, cap: float | None) -> Strike | None:
    return Strike(StrikeType(strike_type), floor, cap) if strike_type else None


def load_markets(connection: duckdb.DuckDBPyConnection, *, active_only: bool) -> list[Market]:
    """Markets as last scanned; with ``active_only``, only those open for trading."""
    rows = connection.execute(
        """
        SELECT id, venue, event_id, event_title, question, rules_text, category, close_ts,
               status, result, fee_rate, outcome_label, exclusive_event,
               strike_type, floor_strike, cap_strike, underlying
        FROM markets
        WHERE status = 'active' OR NOT ?
        ORDER BY id
        """,
        [active_only],
    ).fetchall()
    return [
        Market(
            id=row[0],
            venue=Venue(row[1]),
            event_id=row[2],
            event_title=row[3],
            question=row[4],
            rules_text=row[5],
            category=row[6],
            close_ts=from_storage(row[7]),
            status=row[8],
            result=row[9],
            fee_rate=Fraction(row[10]),
            outcome_label=row[11],
            exclusive_event=row[12],
            strike=_strike(row[13], row[14], row[15]),
            underlying=row[16],
        )
        for row in rows
    ]


def export_markets(connection: duckdb.DuckDBPyConnection, path: Path) -> bool:
    """Write the whole markets table to ``path`` as Parquet; return whether it was replaced."""
    return export_query(connection, "SELECT * FROM markets ORDER BY id", path)


def read_market_export(path: Path, *, active_only: bool) -> list[Market]:
    """Markets from a Parquet export, read without touching the scanner's database."""
    if not path.exists():
        raise FileNotFoundError(
            f"no markets export at {path}; it is written by `marlowe scan` after each scan"
        )
    connection = duckdb.connect()
    try:
        connection.execute(
            f"CREATE VIEW markets AS SELECT * FROM read_parquet({sql_text(str(path))})"
        )
        return load_markets(connection, active_only=active_only)
    finally:
        connection.close()


def read_market_events(path: Path) -> dict[str, str]:
    """Each open market's event, as ``venue:event_id``, from the export; empty if none yet."""
    if not path.exists():
        return {}
    frame = (
        pl.scan_parquet(path)
        .filter(pl.col("status") == "active")
        .select("id", pl.concat_str("venue", pl.lit(":"), "event_id").alias("event"))
        .collect()
    )
    return dict(zip(frame["id"], frame["event"], strict=True))


def record_results(connection: duckdb.DuckDBPyConnection, results: Mapping[str, str]) -> int:
    """Store how markets resolved ('yes' or 'no'); returns how many rows changed."""
    rows = [(result, market_id) for market_id, result in sorted(results.items())]
    if not rows:
        return 0
    connection.executemany("UPDATE markets SET result = ? WHERE id = ?", rows)
    return len(rows)
