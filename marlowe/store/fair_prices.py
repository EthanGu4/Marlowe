"""Fair prices from the coherence engine, one Parquet file per scan under ``date=`` folders.

Stored beside the snapshots rather than in DuckDB, like them, so the dashboard and the
evaluation read them without waiting on the scanner. Probabilities are floats: they are model
outputs, not money.
"""

from datetime import datetime
from pathlib import Path

import polars as pl

from marlowe.clock import to_storage
from marlowe.graph.coherence import CoherenceResult
from marlowe.store.parquet_export import swap_into_place

FAIR_SCHEMA: dict[str, pl.DataType] = {
    "scan_ts": pl.Datetime("us"),
    "market_id": pl.String(),
    "component_id": pl.String(),
    "bid": pl.Float64(),
    "ask": pl.Float64(),
    "fair": pl.Float64(),
    "component_incoherence": pl.Float64(),
}


def fair_prices_path(fair_dir: Path, scan_ts: datetime) -> Path:
    stored = to_storage(scan_ts)
    return fair_dir / f"date={stored:%Y-%m-%d}" / f"{stored:%H%M%S}-fair.parquet"


def write_fair_prices(result: CoherenceResult, scan_ts: datetime, fair_dir: Path) -> Path:
    """Write one scan's fair prices (an empty file if nothing was priced, so it is not redone)."""
    incoherence = {c.component_id: c.incoherence for c in result.components}
    rows = [
        {
            "scan_ts": to_storage(scan_ts),
            "market_id": price.market_id,
            "component_id": price.component_id,
            "bid": price.bid,
            "ask": price.ask,
            "fair": price.fair,
            "component_incoherence": incoherence[price.component_id],
        }
        for price in result.prices
    ]
    path = fair_prices_path(fair_dir, scan_ts)
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + ".partial")
    pl.DataFrame(rows, schema=FAIR_SCHEMA).write_parquet(partial)
    swap_into_place(partial, path)
    return path
