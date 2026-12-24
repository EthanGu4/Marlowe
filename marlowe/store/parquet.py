"""Price snapshots, written as one Parquet file per scan under ``date=YYYY-MM-DD`` folders.

Snapshots are append-only and large, so they live outside DuckDB; DuckDB reads them back
through the ``snapshots`` view. Prices are micro-dollars and sizes micro-shares (Int64).
"""

from collections.abc import Collection, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import duckdb
import polars as pl

from marlowe.clock import from_storage, to_storage
from marlowe.market_data import PriceLevel, Snapshot
from marlowe.money import Micros, MicroShares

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


def snapshot_frame(snapshots: Sequence[Snapshot]) -> pl.DataFrame:
    """Snapshot records as a table in the stored integer columns."""
    return pl.DataFrame([_snapshot_row(s) for s in snapshots], schema=SNAPSHOT_SCHEMA)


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
    frame = snapshot_frame(snapshots)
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


def _scan_ts_from_path(path: Path) -> datetime:
    """Recover a scan's UTC time from its file path: ``date=2026-12-21/120500-kalshi.parquet``."""
    day = path.parent.name.removeprefix("date=")
    clock_time = path.name.split("-", 1)[0]
    return datetime.strptime(f"{day} {clock_time}", "%Y-%m-%d %H%M%S").replace(tzinfo=UTC)


def list_scans(snapshots_dir: Path) -> dict[datetime, list[Path]]:
    """Every scan on disk, oldest first, with the snapshot file of each venue in it."""
    scans: dict[datetime, list[Path]] = {}
    for path in sorted(snapshots_dir.glob("date=*/*.parquet")):
        scans.setdefault(_scan_ts_from_path(path), []).append(path)
    return dict(sorted(scans.items()))


def _level(price: int | None, size: int | None) -> PriceLevel | None:
    if price is None or size is None:
        return None
    return PriceLevel(Micros(price), MicroShares(size))


def read_snapshot_frame(paths: Sequence[Path]) -> pl.DataFrame:
    """Load snapshot files as one table, in the integer columns of ``SNAPSHOT_SCHEMA``."""
    if not paths:
        return pl.DataFrame(schema=SNAPSHOT_SCHEMA)
    return pl.concat([pl.read_parquet(path, schema=SNAPSHOT_SCHEMA) for path in paths])


def snapshot_from_row(row: dict[str, Any]) -> Snapshot:
    """One row of a snapshot table as a record."""
    return Snapshot(
        market_id=row["market_id"],
        ts=from_storage(row["ts"]),
        yes_bid=_level(row["yes_bid"], row["yes_bid_size"]),
        yes_ask=_level(row["yes_ask"], row["yes_ask_size"]),
        no_bid=_level(row["no_bid"], row["no_bid_size"]),
        no_ask=_level(row["no_ask"], row["no_ask_size"]),
        volume=None if row["volume"] is None else MicroShares(row["volume"]),
    )


def read_snapshots(
    paths: Sequence[Path], market_ids: Collection[str] | None = None
) -> list[Snapshot]:
    """Load snapshot files back into records, only for ``market_ids`` if given.

    Filtering happens on the table, before any record is built, so reading a few hundred
    markets out of a scan of 130,000 costs little more than the file read.
    """
    frame = read_snapshot_frame(paths)
    if market_ids is not None:
        frame = frame.filter(pl.col("market_id").is_in(list(market_ids)))
    return [snapshot_from_row(row) for row in frame.iter_rows(named=True)]
