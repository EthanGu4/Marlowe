"""What the dashboard reads, and nothing it writes: Parquet exports and snapshot files.

The scanner holds its database while it runs, so the dashboard reads only files the scanner
rewrites after each round of checks. Money stays in integer micro-dollars until it is shown.
"""

from dataclasses import dataclass
from pathlib import Path

import duckdb
import polars as pl

from marlowe.desk.trades import PaperTrade, TradeStatus, guaranteed_return
from marlowe.store.desk import trade_from_row
from marlowe.store.parquet_export import sql_text
from marlowe.store.reports import ReportPaths

MARKET_COLUMNS = ["id", "venue", "event_title", "question", "outcome_label", "category", "close_ts"]


def read_or_empty(path: Path) -> pl.DataFrame:
    """A Parquet export, or an empty frame before the scanner has written it."""
    return pl.read_parquet(path) if path.exists() else pl.DataFrame()


@dataclass(frozen=True)
class DashboardData:
    markets: pl.DataFrame
    violations: pl.DataFrame
    trades: pl.DataFrame
    checked_scans: pl.DataFrame


def load_dashboard_data(markets_path: Path, reports: ReportPaths) -> DashboardData:
    markets = (
        pl.read_parquet(markets_path, columns=MARKET_COLUMNS)
        if markets_path.exists()
        else pl.DataFrame(schema={column: pl.String for column in MARKET_COLUMNS})
    )
    return DashboardData(
        markets,
        read_or_empty(reports.violations),
        read_or_empty(reports.paper_trades),
        read_or_empty(reports.checked_scans),
    )


def paper_trades(frame: pl.DataFrame) -> list[PaperTrade]:
    return [trade_from_row(row) for row in frame.iter_rows(named=True)]


def trades_table(trades: list[PaperTrade], questions: dict[str, str]) -> pl.DataFrame:
    """One row per entered trade with its legs named and its locked-in return."""
    rows = []
    for trade in trades:
        returns = guaranteed_return(trade)
        if returns is None:
            continue
        rows.append(
            {
                "trade": trade.id,
                "status": str(trade.status),
                "kind": str(trade.detection.subject),
                "bundle": " + ".join(
                    f"{leg.outcome.upper()} {questions.get(leg.market_id, leg.market_id)}"
                    for leg in trade.legs
                ),
                "entered": trade.entry_ts,
                "resolves by": trade.resolve_by_ts,
                "capital $": returns.capital / 1e6,
                "profit $": returns.profit / 1e6,
                "return": returns.total_return,
                "per year": returns.annualized_return,
                "days locked": returns.lock_days,
            }
        )
    return pl.DataFrame(rows)


def desk_totals(trades: list[PaperTrade]) -> dict[str, float]:
    """Headline numbers: chances, entries, capital and guaranteed profit, in dollars."""
    entered = [trade for trade in trades if trade.status is not TradeStatus.GONE]
    capital = sum(trade.capital for trade in entered)
    profit = sum(trade.guaranteed_profit for trade in entered)
    return {
        "flagged chances": len(trades),
        "entered a scan later": len(entered),
        "capital $": capital / 1e6,
        "guaranteed profit $": profit / 1e6,
    }


def price_history(snapshots_dir: Path, market_ids: list[str]) -> pl.DataFrame:
    """Best asks and their sizes for some markets in every scan, in dollars and shares.

    A scan's time comes from its file path (``date=2026-12-23/193316-kalshi.parquet``), so both
    venues' rows from one scan line up even though each venue was read a moment apart.
    """
    if not market_ids or not any(snapshots_dir.glob("date=*/*.parquet")):
        return pl.DataFrame()
    pattern = (snapshots_dir / "date=*" / "*.parquet").as_posix()
    connection = duckdb.connect()
    try:
        result = connection.execute(
            f"""
            SELECT strptime(
                       regexp_extract(filename, 'date=([0-9-]+)', 1) || ' ' ||
                       regexp_extract(filename, '([0-9]{{6}})-[a-z]+[.]parquet$', 1),
                       '%Y-%m-%d %H%M%S') AS scan_ts,
                   market_id,
                   yes_ask / 1e6 AS yes_ask, no_ask / 1e6 AS no_ask,
                   yes_ask_size / 1e6 AS yes_ask_size, no_ask_size / 1e6 AS no_ask_size
            FROM read_parquet({sql_text(pattern)}, filename = true, hive_partitioning = false)
            WHERE list_contains(?, market_id)
            ORDER BY scan_ts, market_id
            """,
            [market_ids],
        )
        rows = result.fetchall()
        columns = [column[0] for column in result.description or []]
        return pl.DataFrame(rows, schema=columns, orient="row")
    finally:
        connection.close()
