"""The labels table: hand-made relations, the answer key for the link finder."""

from dataclasses import dataclass
from datetime import datetime

import duckdb

from marlowe.clock import from_storage, to_storage
from marlowe.links.pair_relation import PairRelation

HUMAN = "human"


@dataclass(frozen=True)
class Label:
    """One judged pair, tied to the rules it was judged against."""

    market_a: str
    market_b: str
    rules_hash_a: str
    rules_hash_b: str
    relation: PairRelation
    labeler: str
    labeled_ts: datetime
    note: str | None = None


def save_label(connection: duckdb.DuckDBPyConnection, label: Label) -> None:
    """Record a label; labelling the same pair again replaces the earlier answer."""
    connection.execute(
        """
        INSERT OR REPLACE INTO labels
            (market_a, market_b, rules_hash_a, rules_hash_b, relation, labeler, note, labeled_ts)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            label.market_a,
            label.market_b,
            label.rules_hash_a,
            label.rules_hash_b,
            str(label.relation),
            label.labeler,
            label.note,
            to_storage(label.labeled_ts),
        ],
    )


def load_labels(connection: duckdb.DuckDBPyConnection, labeler: str = HUMAN) -> list[Label]:
    """Every label from one labeler, oldest first."""
    rows = connection.execute(
        """
        SELECT market_a, market_b, rules_hash_a, rules_hash_b, relation, labeler, labeled_ts, note
        FROM labels WHERE labeler = ? ORDER BY labeled_ts, market_a, market_b
        """,
        [labeler],
    ).fetchall()
    return [
        Label(
            market_a=row[0],
            market_b=row[1],
            rules_hash_a=row[2],
            rules_hash_b=row[3],
            relation=PairRelation(row[4]),
            labeler=row[5],
            labeled_ts=from_storage(row[6]),
            note=row[7],
        )
        for row in rows
    ]
