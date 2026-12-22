"""Price snapshots, written as one Parquet file per scan under ``date=YYYY-MM-DD`` folders.

Snapshots are append-only and large, so they live outside DuckDB; DuckDB reads them back
through the ``snapshots`` view. Prices are micro-dollars and sizes micro-shares (Int64).
"""

from collections.abc import Sequence
from datetime import datetime
from pathlib import Path

import duckdb
import polars as pl

from marlowe.clock import to_storage
from marlowe.market_data import PriceLevel, Snapshot

SNAPSHOT_SCHEMA: dict[str, pl.DataType] = {
    "market_id": pl.String(),
    "ts": pl.Datetime("us"),
    "yes_bid": pl.Int64(),
    "yes_bid_size": pl.Int64(),
    "yes_ask": pl.Int64(),
    "yes_ask_size": pl.Int64(),
    "no_bid": pl.Int64(),
    "no_bid_size": pl.Int64(),
    "no_ask": pl.Int64(),
    "no_ask_size": pl.Int64(),
    "volume": pl.Int64(),
}


def _level_columns(name: str, level: PriceLevel | None) -> dict[str, int | None]:
    if level is None:
        return {name: None, f"{name}_size": None}
    return {name: level.price, f"{name}_size": level.size}


def _snapshot_row(snapshot: Snapshot) -> dict[str, object]:
    return {
        "market_id": snapshot.market_id,
        "ts": to_storage(snapshot.ts),
        **_level_columns("yes_bid", snapshot.yes_bid),
        **_level_columns("yes_ask", snapshot.yes_ask),
        **_level_columns("no_bid", snapshot.no_bid),
        **_level_columns("no_ask", snapshot.no_ask),
        "volume": snapshot.volume,
    }


def write_snapshots(
    snapshots: Sequence[Snapshot], snapshots_dir: Path, scan_ts: datetime, source: str
) -> Path | None:
    """Write one scan's snapshots from one source; return the file path, or None if empty.

    The file name holds the scan time and source, so concurrent venues never collide and a
    rerun of the same scan overwrites rather than duplicates.
    """
    if not snapshots:
        return None
    stored_ts = to_storage(scan_ts)
    folder = snapshots_dir / f"date={stored_ts:%Y-%m-%d}"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{stored_ts:%H%M%S}-{source}.parquet"
    frame = pl.DataFrame([_snapshot_row(s) for s in snapshots], schema=SNAPSHOT_SCHEMA)
    temporary = path.with_suffix(".parquet.tmp")
    frame.write_parquet(temporary)
    temporary.replace(path)  # atomic, so readers never see a half-written file
    return path


def create_snapshots_view(connection: duckdb.DuckDBPyConnection, snapshots_dir: Path) -> None:
    """Expose every snapshot file as the ``snapshots`` view (requires at least one file).

    The view is temporary, so it also works on a read-only connection and is never saved.
    """
    pattern = (snapshots_dir / "date=*" / "*.parquet").as_posix()
    connection.execute(
        f"CREATE OR REPLACE TEMP VIEW snapshots AS "
        f"SELECT * FROM read_parquet('{pattern}', hive_partitioning = true)"
    )
