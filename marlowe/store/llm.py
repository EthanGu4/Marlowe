"""LLM batches and judgements: the cache of answers and the ledger the spending cap reads.

A pair's row is written as ``pending`` when its batch is submitted, so a crash between submit
and collect loses nothing: the next run collects the batch. Until then the batch's worst-case
cost stays reserved against the cap.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

import duckdb

from marlowe.clock import to_storage
from marlowe.links.llm_cost import TokenUsage
from marlowe.money import Micros

PENDING = "pending"
SUCCEEDED = "succeeded"
INVALID = "invalid"  # billed, but the answer did not parse or broke the schema
REFUSED = "refused"  # billed; the model declined
TRUNCATED = "truncated"  # billed; ran out of max_tokens or context before answering
FAILED = "failed"  # errored, expired or canceled: not billed, so the pair may be sent again
NO_COST = Micros(0)


@dataclass(frozen=True)
class PairRequest:
    """One pair in a submitted batch, with the rules it was judged against."""

    custom_id: str
    market_a: str
    market_b: str
    rules_hash_a: str
    rules_hash_b: str


@dataclass(frozen=True)
class JudgementRecord:
    """What came back for one request."""

    custom_id: str
    status: str
    relation: str | None = None
    confidence: float | None = None
    evidence_ok: bool | None = None
    response_json: str | None = None
    error: str | None = None
    usage: TokenUsage | None = None
    cost: Micros = NO_COST


@dataclass(frozen=True)
class StoredJudgement:
    """A succeeded judgement, as the evaluation reads it."""

    market_a: str
    market_b: str
    rules_hash_a: str
    rules_hash_b: str
    relation: str
    confidence: float
    evidence_ok: bool


def record_batch(
    connection: duckdb.DuckDBPyConnection,
    *,
    batch_id: str,
    model: str,
    prompt_version: str,
    requests: Sequence[PairRequest],
    reserved: Micros,
    submitted_ts: datetime,
) -> None:
    """Remember a submitted batch and mark each of its pairs pending, in one transaction."""
    connection.execute("BEGIN TRANSACTION")
    try:
        connection.execute(
            "INSERT INTO llm_batches VALUES (?, ?, ?, ?, ?, ?, NULL)",
            [batch_id, model, prompt_version, len(requests), reserved, to_storage(submitted_ts)],
        )
        connection.executemany(
            """
            INSERT INTO llm_judgements (
                custom_id, batch_id, market_a, market_b, rules_hash_a, rules_hash_b,
                model, prompt_version, status
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                [
                    request.custom_id,
                    batch_id,
                    request.market_a,
                    request.market_b,
                    request.rules_hash_a,
                    request.rules_hash_b,
                    model,
                    prompt_version,
                    PENDING,
                ]
                for request in requests
            ],
        )
        connection.execute("COMMIT")
    except Exception:
        connection.execute("ROLLBACK")
        raise


def record_results(
    connection: duckdb.DuckDBPyConnection,
    batch_id: str,
    records: Sequence[JudgementRecord],
    collected_ts: datetime,
) -> None:
    """Store a batch's answers and costs and release its reservation, in one transaction."""
    connection.execute("BEGIN TRANSACTION")
    try:
        connection.executemany(
            """
            UPDATE llm_judgements SET
                status = ?, relation = ?, confidence = ?, evidence_ok = ?, response_json = ?,
                error = ?, input_tokens = ?, output_tokens = ?, cache_write_tokens = ?,
                cache_read_tokens = ?, cost_micros = ?, received_ts = ?
            WHERE custom_id = ? AND batch_id = ?
            """,
            [
                [
                    record.status,
                    record.relation,
                    record.confidence,
                    record.evidence_ok,
                    record.response_json,
                    record.error,
                    record.usage.input_tokens if record.usage else None,
                    record.usage.output_tokens if record.usage else None,
                    record.usage.cache_write_tokens if record.usage else None,
                    record.usage.cache_read_tokens if record.usage else None,
                    record.cost,
                    to_storage(collected_ts),
                    record.custom_id,
                    batch_id,
                ]
                for record in records
            ],
        )
        # A request the results never mention (rare) cost nothing and may be sent again.
        connection.execute(
            "UPDATE llm_judgements SET status = ?, error = 'missing from batch results', "
            "cost_micros = 0 WHERE batch_id = ? AND status = ?",
            [FAILED, batch_id, PENDING],
        )
        connection.execute(
            "UPDATE llm_batches SET collected_ts = ? WHERE batch_id = ?",
            [to_storage(collected_ts), batch_id],
        )
        connection.execute("COMMIT")
    except Exception:
        connection.execute("ROLLBACK")
        raise


def pending_requests(connection: duckdb.DuckDBPyConnection, batch_id: str) -> list[PairRequest]:
    """The pairs of a batch still awaiting their answers."""
    rows = connection.execute(
        """
        SELECT custom_id, market_a, market_b, rules_hash_a, rules_hash_b FROM llm_judgements
        WHERE batch_id = ? AND status = ? ORDER BY custom_id
        """,
        [batch_id, PENDING],
    ).fetchall()
    return [PairRequest(*row) for row in rows]


def uncollected_batches(connection: duckdb.DuckDBPyConnection) -> list[str]:
    """Batches submitted but not yet collected, oldest first."""
    rows = connection.execute(
        "SELECT batch_id FROM llm_batches WHERE collected_ts IS NULL ORDER BY submitted_ts"
    ).fetchall()
    return [row[0] for row in rows]


def committed_spend(connection: duckdb.DuckDBPyConnection) -> Micros:
    """Money spent on collected requests plus the worst case of every uncollected batch."""
    [(spent,)] = connection.execute(
        "SELECT coalesce(sum(cost_micros), 0) FROM llm_judgements"
    ).fetchall()
    [(reserved,)] = connection.execute(
        "SELECT coalesce(sum(reserved_micros), 0) FROM llm_batches WHERE collected_ts IS NULL"
    ).fetchall()
    return Micros(int(spent) + int(reserved))


def judged_pairs(
    connection: duckdb.DuckDBPyConnection, model: str, prompt_version: str
) -> set[tuple[str, str, str, str]]:
    """(market_a, market_b, rules_hash_a, rules_hash_b) already answered or awaiting an answer.

    Failed requests are left out, so they are retried; every other outcome, including a
    refusal or an invalid answer, was billed and is not paid for twice.
    """
    rows = connection.execute(
        """
        SELECT DISTINCT market_a, market_b, rules_hash_a, rules_hash_b FROM llm_judgements
        WHERE model = ? AND prompt_version = ? AND status <> ?
        """,
        [model, prompt_version, FAILED],
    ).fetchall()
    return {(row[0], row[1], row[2], row[3]) for row in rows}


def load_judgements(
    connection: duckdb.DuckDBPyConnection, model: str, prompt_version: str
) -> list[StoredJudgement]:
    """Every succeeded judgement from one model and prompt version."""
    rows = connection.execute(
        """
        SELECT market_a, market_b, rules_hash_a, rules_hash_b, relation, confidence, evidence_ok
        FROM llm_judgements
        WHERE model = ? AND prompt_version = ? AND status = ?
        ORDER BY market_a, market_b
        """,
        [model, prompt_version, SUCCEEDED],
    ).fetchall()
    return [StoredJudgement(*row) for row in rows]
