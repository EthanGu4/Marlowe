"""The markets table: write each scan's markets, read them back for linking."""

from collections.abc import Iterable
from datetime import datetime
from decimal import Decimal
from fractions import Fraction

import duckdb
import polars as pl

from marlowe.clock import from_storage, to_storage
from marlowe.market_data import Market, Strike, StrikeType, Venue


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


def _strike(strike_type: str | None, floor: float | None, cap: float | None) -> Strike | None:
    return Strike(StrikeType(strike_type), floor, cap) if strike_type else None


def load_active_markets(connection: duckdb.DuckDBPyConnection) -> list[Market]:
    """Every market whose last scan saw it open for trading."""
    rows = connection.execute(
        """
        SELECT id, venue, event_id, event_title, question, rules_text, category, close_ts,
               status, result, fee_rate, outcome_label, exclusive_event,
               strike_type, floor_strike, cap_strike
        FROM markets
        WHERE status = 'active'
        ORDER BY id
        """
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
        )
        for row in rows
    ]
