"""The paper_trades table, and the flagged episodes the desk has not traded yet."""

import json
from collections.abc import Iterable, Mapping
from datetime import datetime
from typing import Any

import duckdb

from marlowe.checks.pairs import Leg, Outcome
from marlowe.clock import from_storage, to_storage
from marlowe.desk.trades import Detection, PaperTrade, TradeStatus
from marlowe.money import Micros, MicroShares
from marlowe.store.violations import Ledger


def _legs_json(legs: Iterable[Leg]) -> str:
    return json.dumps(
        [
            {
                "market_id": leg.market_id,
                "outcome": str(leg.outcome),
                "price": leg.price,
                "available": leg.available,
                "shares": leg.shares,
                "cost": leg.cost,
                "fee": leg.fee,
            }
            for leg in legs
        ]
    )


def _legs_from_json(text: str) -> tuple[Leg, ...]:
    return tuple(
        Leg(
            market_id=row["market_id"],
            outcome=Outcome(row["outcome"]),
            price=Micros(row["price"]),
            available=MicroShares(row["available"]),
            shares=MicroShares(row["shares"]),
            cost=Micros(row["cost"]),
            fee=Micros(row["fee"]),
        )
        for row in json.loads(text)
    )


TRADE_COLUMNS = (
    "id",
    "subject",
    "subject_id",
    "detected_ts",
    "entry_ts",
    "status",
    "legs",
    "size",
    "cost",
    "fees",
    "guaranteed_payout",
    "resolve_by_ts",
    "settled_ts",
    "settled_payout",
)


def _stored(ts: datetime | None) -> datetime | None:
    return to_storage(ts) if ts is not None else None


def _read(ts: datetime | None) -> datetime | None:
    return from_storage(ts) if ts is not None else None


def save_trades(connection: duckdb.DuckDBPyConnection, trades: Iterable[PaperTrade]) -> None:
    """Insert new trades and update settled ones (a trade's entry never changes)."""
    rows = [
        [
            trade.id,
            str(trade.detection.subject),
            trade.detection.subject_id,
            to_storage(trade.detection.detected_ts),
            to_storage(trade.entry_ts),
            str(trade.status),
            _legs_json(trade.legs),
            trade.size,
            trade.cost,
            trade.fees,
            trade.guaranteed_payout,
            _stored(trade.resolve_by_ts),
            _stored(trade.settled_ts),
            trade.settled_payout,
        ]
        for trade in trades
    ]
    if not rows:  # DuckDB's executemany refuses an empty list
        return
    connection.executemany(
        """
        INSERT INTO paper_trades VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT (id) DO UPDATE SET
            status = excluded.status,
            settled_ts = excluded.settled_ts,
            settled_payout = excluded.settled_payout
        """,
        rows,
    )


def load_trades(
    connection: duckdb.DuckDBPyConnection, status: TradeStatus | None = None
) -> list[PaperTrade]:
    """Every trade, or those with one status, in entry order."""
    rows = connection.execute(
        f"""
        SELECT {", ".join(TRADE_COLUMNS)}
        FROM paper_trades WHERE ? IS NULL OR status = ? ORDER BY entry_ts, id
        """,
        [str(status) if status else None, str(status) if status else None],
    ).fetchall()
    return [trade_from_row(dict(zip(TRADE_COLUMNS, row, strict=True))) for row in rows]


def trade_from_row(row: Mapping[str, Any]) -> PaperTrade:
    """A trade from one stored row, from the database or its Parquet export."""
    payout = row["settled_payout"]
    return PaperTrade(
        id=row["id"],
        detection=Detection(
            Ledger(row["subject"]), row["subject_id"], from_storage(row["detected_ts"])
        ),
        entry_ts=from_storage(row["entry_ts"]),
        status=TradeStatus(row["status"]),
        legs=_legs_from_json(row["legs"]),
        size=MicroShares(row["size"]),
        cost=Micros(row["cost"]),
        fees=Micros(row["fees"]),
        guaranteed_payout=Micros(row["guaranteed_payout"]),
        resolve_by_ts=_read(row["resolve_by_ts"]),
        settled_ts=_read(row["settled_ts"]),
        settled_payout=Micros(payout) if payout is not None else None,
    )


def untraded_detections(connection: duckdb.DuckDBPyConnection) -> list[Detection]:
    """Episodes that cleared the buffer and have no trade yet, oldest first."""
    rows = connection.execute(
        """
        SELECT v.subject, v.link_id, v.first_flagged_ts
        FROM violations v
        WHERE v.first_flagged_ts IS NOT NULL
          AND NOT EXISTS (
              SELECT 1 FROM paper_trades t
              WHERE t.subject_id = v.link_id AND t.detected_ts = v.first_flagged_ts
          )
        ORDER BY v.first_flagged_ts, v.link_id
        """
    ).fetchall()
    return [Detection(Ledger(row[0]), row[1], from_storage(row[2])) for row in rows]


def markets_awaiting_results(connection: duckdb.DuckDBPyConnection, now: datetime) -> list[str]:
    """Markets in open paper trades that have closed but have no result stored yet."""
    held = sorted(
        {leg.market_id for trade in load_trades(connection, TradeStatus.OPEN) for leg in trade.legs}
    )
    if not held:
        return []
    rows = connection.execute(
        """
        SELECT id FROM markets
        WHERE id IN (SELECT unnest(?)) AND result IS NULL AND close_ts <= ?
        ORDER BY id
        """,
        [held, to_storage(now)],
    ).fetchall()
    return [row[0] for row in rows]
