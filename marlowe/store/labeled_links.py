"""The hand-label export: how labels in the research database reach the scanner's checks.

The research commands write it after labeling; the scanner reads it each cycle. A file, not a
shared database, so neither side ever waits on the other's DuckDB lock (the same reason the
scanner exports its markets).
"""

import logging
import os
from collections.abc import Sequence
from pathlib import Path

import polars as pl

from marlowe.clock import from_storage, to_storage
from marlowe.links.pair_relation import PairRelation
from marlowe.store.labels import Label

logger = logging.getLogger(__name__)

_SCHEMA: dict[str, pl.DataType | type[pl.DataType]] = {
    "market_a": pl.String,
    "market_b": pl.String,
    "rules_hash_a": pl.String,
    "rules_hash_b": pl.String,
    "relation": pl.String,
    "labeler": pl.String,
    "labeled_ts": pl.Datetime("us"),
}


def export_labeled_links(labels: Sequence[Label], path: Path) -> bool:
    """Write the labels that claim a link; return whether the file was replaced.

    Written beside the target and swapped in, so the scanner never reads half a file. On
    Windows the swap fails while the scanner has the old file open; the next export retries.
    """
    rows = [
        {
            "market_a": label.market_a,
            "market_b": label.market_b,
            "rules_hash_a": label.rules_hash_a,
            "rules_hash_b": label.rules_hash_b,
            "relation": str(label.relation),
            "labeler": label.labeler,
            "labeled_ts": to_storage(label.labeled_ts),
        }
        for label in labels
        if label.relation.is_link
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + ".partial")
    pl.DataFrame(rows, schema=_SCHEMA).write_parquet(partial)
    try:
        os.replace(partial, path)
    except PermissionError:
        logger.warning("Labeled links export %s is in use; keeping the previous one", path)
        partial.unlink(missing_ok=True)
        return False
    return True


def read_labeled_links(path: Path) -> list[Label]:
    """The exported link labels; none if nothing has been exported yet."""
    if not path.exists():
        return []
    return [
        Label(
            market_a=row["market_a"],
            market_b=row["market_b"],
            rules_hash_a=row["rules_hash_a"],
            rules_hash_b=row["rules_hash_b"],
            relation=PairRelation(row["relation"]),
            labeler=row["labeler"],
            labeled_ts=from_storage(row["labeled_ts"]),
        )
        for row in pl.read_parquet(path).iter_rows(named=True)
    ]
