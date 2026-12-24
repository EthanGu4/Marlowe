"""Judgements from local models (link classifiers), stored for scoring against hand labels."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

import duckdb

from marlowe.clock import to_storage
from marlowe.links.pair_relation import PairRelation


@dataclass(frozen=True)
class StoredJudgement:
    """A model's answer for one pair, as the evaluation reads it."""

    market_a: str
    market_b: str
    rules_hash_a: str
    rules_hash_b: str
    relation: str
    confidence: float
    evidence_ok: bool  # False would mean the answer quoted rules text that is not there


@dataclass(frozen=True)
class ModelJudgement:
    market_a: str
    market_b: str
    rules_hash_a: str
    rules_hash_b: str
    relation: PairRelation
    confidence: float


def save_model_judgements(
    connection: duckdb.DuckDBPyConnection,
    model: str,
    judgements: Sequence[ModelJudgement],
    judged_ts: datetime,
) -> None:
    """Record judgements; judging the same pair against the same rules again replaces it."""
    if not judgements:  # DuckDB's executemany refuses an empty list
        return
    connection.executemany(
        """
        INSERT OR REPLACE INTO model_judgements
            (market_a, market_b, rules_hash_a, rules_hash_b, model, relation, confidence,
             judged_ts)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            [
                j.market_a,
                j.market_b,
                j.rules_hash_a,
                j.rules_hash_b,
                model,
                str(j.relation),
                j.confidence,
                to_storage(judged_ts),
            ]
            for j in judgements
        ],
    )


def load_model_judgements(
    connection: duckdb.DuckDBPyConnection, model: str
) -> list[StoredJudgement]:
    """One model's judgements, shaped for ``evaluate.finder``.

    A local model quotes no evidence, so there is nothing to check: ``evidence_ok`` is True.
    """
    rows = connection.execute(
        """
        SELECT market_a, market_b, rules_hash_a, rules_hash_b, relation, confidence
        FROM model_judgements WHERE model = ? ORDER BY market_a, market_b
        """,
        [model],
    ).fetchall()
    return [
        StoredJudgement(a, b, hash_a, hash_b, relation, confidence, evidence_ok=True)
        for a, b, hash_a, hash_b, relation, confidence in rows
    ]
