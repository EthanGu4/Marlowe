"""The link_groups table: save the groups found in a run, read verified ones back."""

from collections.abc import Iterable
from datetime import datetime

import duckdb
import polars as pl

from marlowe.clock import to_storage
from marlowe.links.groups import GroupKind, LinkGroup

_GROUP_SCHEMA: dict[str, pl.DataType | type[pl.DataType]] = {
    "id": pl.String,
    "venue": pl.String,
    "event_id": pl.String,
    "kind": pl.String,
    "market_ids": pl.List(pl.String),
    "rules_hashes": pl.List(pl.String),
    "outcomes": pl.List(pl.List(pl.Boolean)),
    "evidence": pl.String,
    "verified": pl.Boolean,
}


def save_groups(
    connection: duckdb.DuckDBPyConnection, groups: Iterable[LinkGroup], seen_ts: datetime
) -> int:
    """Insert new groups and refresh the verdict on known ones; return how many were written."""
    frame = pl.DataFrame(
        [
            {
                "id": group.id,
                "venue": group.venue,
                "event_id": group.event_id,
                "kind": str(group.kind),
                "market_ids": list(group.market_ids),
                "rules_hashes": list(group.rules_hashes),
                "outcomes": [list(row) for row in group.outcomes],
                "evidence": group.evidence,
                "verified": group.verified,
            }
            for group in groups
        ],
        schema=_GROUP_SCHEMA,
    )
    if frame.is_empty():
        return 0
    stored_ts = to_storage(seen_ts)
    connection.register("incoming_groups", frame.to_arrow())
    try:
        connection.execute(
            """
            INSERT INTO link_groups (
                id, venue, event_id, kind, market_ids, rules_hashes, outcomes, evidence,
                verified, first_seen_ts, updated_ts
            )
            SELECT *, ?, ? FROM incoming_groups
            ON CONFLICT (id) DO UPDATE SET
                rules_hashes = excluded.rules_hashes,
                evidence = excluded.evidence,
                verified = excluded.verified,
                updated_ts = excluded.updated_ts
            """,
            [stored_ts, stored_ts],
        )
    finally:
        connection.unregister("incoming_groups")
    return frame.height


def load_verified_groups(connection: duckdb.DuckDBPyConnection) -> list[LinkGroup]:
    """Every verified group, for the group checks."""
    rows = connection.execute(
        """
        SELECT venue, event_id, kind, market_ids, rules_hashes, outcomes, evidence, verified
        FROM link_groups WHERE verified ORDER BY id
        """
    ).fetchall()
    return [
        LinkGroup(
            venue=row[0],
            event_id=row[1],
            kind=GroupKind(row[2]),
            market_ids=tuple(row[3]),
            rules_hashes=tuple(row[4]),
            outcomes=tuple(tuple(outcome) for outcome in row[5]),
            evidence=row[6],
            verified=row[7],
        )
        for row in rows
    ]
