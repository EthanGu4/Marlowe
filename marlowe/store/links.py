"""The links table: save the links found in a run, read verified ones back for checks."""

from collections.abc import Iterable
from datetime import datetime

import duckdb
import polars as pl

from marlowe.clock import to_storage
from marlowe.links.link import Link, LinkSource, Relation

_LINK_SCHEMA = {
    "id": pl.String,
    "market_a": pl.String,
    "market_b": pl.String,
    "relation": pl.String,
    "source": pl.String,
    "confidence": pl.Float64,
    "evidence": pl.String,
    "verified": pl.Boolean,
    "rules_hash_a": pl.String,
    "rules_hash_b": pl.String,
}


def save_links(
    connection: duckdb.DuckDBPyConnection, links: Iterable[Link], seen_ts: datetime
) -> int:
    """Insert new links and refresh the evidence of known ones; return how many were written.

    Rediscovering a link re-judges it against the markets' current rules, so a rules change
    that breaks the template turns a verified link unverified on the next run.
    """
    frame = pl.DataFrame(
        [
            {
                "id": link.id,
                "market_a": link.market_a,
                "market_b": link.market_b,
                "relation": str(link.relation),
                "source": str(link.source),
                "confidence": link.confidence,
                "evidence": link.evidence,
                "verified": link.verified,
                "rules_hash_a": link.rules_hash_a,
                "rules_hash_b": link.rules_hash_b,
            }
            for link in links
        ],
        schema=_LINK_SCHEMA,
    )
    if frame.is_empty():
        return 0
    stored_ts = to_storage(seen_ts)
    connection.register("incoming_links", frame.to_arrow())
    try:
        connection.execute(
            """
            INSERT INTO links (
                id, market_a, market_b, relation, source, confidence, evidence, verified,
                rules_hash_a, rules_hash_b, first_seen_ts, updated_ts
            )
            SELECT *, ?, ? FROM incoming_links
            ON CONFLICT (id) DO UPDATE SET
                confidence = excluded.confidence,
                evidence = excluded.evidence,
                verified = excluded.verified,
                rules_hash_a = excluded.rules_hash_a,
                rules_hash_b = excluded.rules_hash_b,
                updated_ts = excluded.updated_ts
            """,
            [stored_ts, stored_ts],
        )
    finally:
        connection.unregister("incoming_links")
    return frame.height


def retire_links(
    connection: duckdb.DuckDBPyConnection, source: LinkSource, keep: Iterable[str]
) -> int:
    """Mark unverified every link from ``source`` not in ``keep``; return how many changed.

    Hand labels can be revised; a link a person takes back must stop counting as verified.
    """
    keep_ids = sorted(set(keep))
    before = connection.execute(
        "SELECT count(*) FROM links WHERE source = ? AND verified", [str(source)]
    ).fetchall()[0][0]
    connection.execute(
        "UPDATE links SET verified = false "
        "WHERE source = ? AND verified AND NOT list_contains(?, id)",
        [str(source), keep_ids],
    )
    after = connection.execute(
        "SELECT count(*) FROM links WHERE source = ? AND verified", [str(source)]
    ).fetchall()[0][0]
    return int(before - after)


def load_verified_links(connection: duckdb.DuckDBPyConnection) -> list[Link]:
    """Every verified link, for the price checks."""
    rows = connection.execute(
        """
        SELECT market_a, market_b, relation, source, confidence, evidence, verified,
               rules_hash_a, rules_hash_b
        FROM links WHERE verified ORDER BY id
        """
    ).fetchall()
    return [
        Link(
            market_a=row[0],
            market_b=row[1],
            relation=Relation(row[2]),
            source=LinkSource(row[3]),
            confidence=row[4],
            evidence=row[5],
            verified=row[6],
            rules_hash_a=row[7],
            rules_hash_b=row[8],
        )
        for row in rows
    ]
