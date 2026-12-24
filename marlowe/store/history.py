"""The settled-history dataset on disk: markets and their hourly quotes, one file per series.

    history/markets/<venue>-<series>.parquet   settled markets, the markets table's columns
    history/quotes/<venue>-<series>.parquet    market_id, ts, bid, ask (micro-dollars)

One file per series makes the download resumable: a series whose markets file exists is done,
and the quotes are written first, so a crash between the two only means fetching it again.
A series with nothing settled still gets an empty markets file, so it is not asked again.
"""

from collections.abc import Sequence
from pathlib import Path

import polars as pl

from marlowe.clock import to_storage
from marlowe.market_data import HistoryQuote, Market, Venue
from marlowe.store.markets import market_frame, read_market_export
from marlowe.store.parquet_export import swap_into_place

QUOTE_SCHEMA: dict[str, pl.DataType] = {
    "market_id": pl.String(),
    "ts": pl.Datetime("us"),
    "bid": pl.Int64(),
    "ask": pl.Int64(),
}


def _name(venue: Venue, series: str) -> str:
    return f"{venue}-{series}.parquet"


def history_markets_path(history_dir: Path, venue: Venue, series: str) -> Path:
    return history_dir / "markets" / _name(venue, series)


def history_quotes_path(history_dir: Path, venue: Venue, series: str) -> Path:
    return history_dir / "quotes" / _name(venue, series)


def _write(frame: pl.DataFrame, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + ".partial")
    frame.write_parquet(partial)
    swap_into_place(partial, path)


def quote_frame(quotes: Sequence[HistoryQuote]) -> pl.DataFrame:
    rows = [
        {"market_id": q.market_id, "ts": to_storage(q.ts), "bid": q.bid, "ask": q.ask}
        for q in quotes
    ]
    return pl.DataFrame(rows, schema=QUOTE_SCHEMA)


def write_series_history(
    history_dir: Path,
    venue: Venue,
    series: str,
    markets: Sequence[Market],
    quotes: Sequence[HistoryQuote],
) -> None:
    """Store one series' history, quotes first so the markets file marks it complete."""
    _write(quote_frame(quotes), history_quotes_path(history_dir, venue, series))
    _write(market_frame(markets), history_markets_path(history_dir, venue, series))


def finished_series(history_dir: Path, venue: Venue) -> set[str]:
    """Series of a venue already downloaded."""
    prefix = f"{venue}-"
    return {
        path.stem.removeprefix(prefix)
        for path in (history_dir / "markets").glob(f"{prefix}*.parquet")
    }


def read_history_markets(history_dir: Path) -> list[Market]:
    """Every settled market in the dataset."""
    markets: list[Market] = []
    for path in sorted((history_dir / "markets").glob("*.parquet")):
        markets.extend(read_market_export(path, active_only=False))
    return markets


def read_history_quotes(history_dir: Path) -> pl.DataFrame:
    """Every hourly quote in the dataset, as one frame."""
    paths = sorted((history_dir / "quotes").glob("*.parquet"))
    if not paths:
        return pl.DataFrame(schema=QUOTE_SCHEMA)
    return pl.concat([pl.read_parquet(path) for path in paths])
