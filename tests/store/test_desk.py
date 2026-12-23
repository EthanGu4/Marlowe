from datetime import UTC, datetime, timedelta

import duckdb

from marlowe.checks.pairs import Leg, Outcome
from marlowe.clock import utc_now
from marlowe.desk.trades import Detection, PaperTrade, TradeStatus
from marlowe.money import Micros, MicroShares
from marlowe.store.desk import markets_awaiting_results, save_trades
from marlowe.store.markets import record_results, upsert_markets
from marlowe.store.violations import Ledger
from tests.factories import make_market

NOW = datetime(2027, 1, 10, tzinfo=UTC)


def _leg(market_id: str) -> Leg:
    return Leg(
        market_id,
        Outcome.YES,
        Micros(500_000),
        MicroShares(1),
        MicroShares(1),
        Micros(1),
        Micros(0),
    )


def _trade(status: TradeStatus, *market_ids: str) -> PaperTrade:
    detected = NOW - timedelta(days=30)
    detection = Detection(Ledger.LABELED, f"link-{status}", detected)
    return PaperTrade(
        detection.trade_id,
        detection,
        detected,
        status,
        tuple(_leg(market_id) for market_id in market_ids),
        MicroShares(1),
        Micros(1),
        Micros(0),
        Micros(1),
        NOW,
    )


def test_asks_only_for_closed_unresolved_markets_held_open(
    connection: duckdb.DuckDBPyConnection,
) -> None:
    closed = NOW - timedelta(days=1)
    upsert_markets(
        connection,
        [
            make_market(id="kalshi:CLOSED", close_ts=closed),
            make_market(id="kalshi:RESOLVED", close_ts=closed),
            make_market(id="kalshi:LATER", close_ts=NOW + timedelta(days=1)),
            make_market(id="kalshi:NOT_HELD", close_ts=closed),
            make_market(id="kalshi:GONE", close_ts=closed),
        ],
        utc_now(),
    )
    record_results(connection, {"kalshi:RESOLVED": "no"})
    save_trades(
        connection,
        [
            _trade(TradeStatus.OPEN, "kalshi:CLOSED", "kalshi:RESOLVED", "kalshi:LATER"),
            _trade(TradeStatus.GONE, "kalshi:GONE"),
        ],
    )
    assert markets_awaiting_results(connection, NOW) == ["kalshi:CLOSED"]


def test_nothing_to_ask_without_open_trades(connection: duckdb.DuckDBPyConnection) -> None:
    assert markets_awaiting_results(connection, NOW) == []
