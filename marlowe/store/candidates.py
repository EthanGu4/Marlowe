"""The candidates table: the link finder's queue of pairs to judge."""

from collections.abc import Sequence
from datetime import datetime

import duckdb
import polars as pl

from marlowe.clock import to_storage
from marlowe.links.candidates import CandidatePair


def replace_candidates(
    connection: duckdb.DuckDBPyConnection, pairs: Sequence[CandidatePair], found_ts: datetime
) -> None:
    """Swap in a fresh queue; ``pairs`` must already be in priority order."""
    frame = pl.DataFrame(
        {
            "market_a": [pair.market_a for pair in pairs],
            "market_b": [pair.market_b for pair in pairs],
            "similarity": [pair.similarity for pair in pairs],
            "cross_venue": [pair.cross_venue for pair in pairs],
            "priority": list(range(1, len(pairs) + 1)),
        },
        schema={
            "market_a": pl.String,
            "market_b": pl.String,
            "similarity": pl.Float64,
            "cross_venue": pl.Boolean,
            "priority": pl.Int32,
        },
    )
    connection.register("incoming_candidates", frame.to_arrow())
    connection.execute("BEGIN TRANSACTION")
    try:
        connection.execute("DELETE FROM candidates")
        connection.execute(
            """
            INSERT INTO candidates
            SELECT market_a, market_b, similarity, cross_venue, priority, ?
            FROM incoming_candidates
            """,
            [to_storage(found_ts)],
        )
        connection.execute("COMMIT")
    except Exception:
        connection.execute("ROLLBACK")
        raise
    finally:
        connection.unregister("incoming_candidates")


def load_candidates(
    connection: duckdb.DuckDBPyConnection, *, limit: int | None = None
) -> list[CandidatePair]:
    """The queue in priority order, optionally only its first ``limit`` pairs."""
    rows = connection.execute(
        """
        SELECT market_a, market_b, similarity, cross_venue
        FROM candidates ORDER BY priority LIMIT ?
        """,
        [limit],
    ).fetchall()
    return [CandidatePair(row[0], row[1], row[2], row[3]) for row in rows]
