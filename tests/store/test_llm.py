from datetime import UTC, datetime
from pathlib import Path

import duckdb
import pytest

from marlowe.links.llm_cost import TokenUsage
from marlowe.money import Micros
from marlowe.store.db import connect_research
from marlowe.store.llm import (
    FAILED,
    SUCCEEDED,
    JudgementRecord,
    PairRequest,
    StoredJudgement,
    committed_spend,
    judged_pairs,
    load_judgements,
    record_batch,
    record_results,
    uncollected_batches,
)

NOW = datetime(2026, 12, 22, 18, 0, tzinfo=UTC)
FIRST = PairRequest("id1", "kalshi:A", "polymarket:B", "ha", "hb")
SECOND = PairRequest("id2", "kalshi:C", "kalshi:D", "hc", "hd")


@pytest.fixture
def research(tmp_path: Path) -> duckdb.DuckDBPyConnection:
    connection = connect_research(tmp_path / "research.duckdb")
    record_batch(
        connection,
        batch_id="batch1",
        model="claude-opus-5-5",
        prompt_version="v1",
        requests=[FIRST, SECOND],
        reserved=Micros(80_000),
        submitted_ts=NOW,
    )
    return connection


def test_a_submitted_batch_reserves_its_worst_case(research: duckdb.DuckDBPyConnection) -> None:
    assert uncollected_batches(research) == ["batch1"]
    assert committed_spend(research) == 80_000
    # Pending pairs count as judged, so they are never sent twice.
    assert judged_pairs(research, "claude-opus-5-5", "v1") == {
        ("kalshi:A", "polymarket:B", "ha", "hb"),
        ("kalshi:C", "kalshi:D", "hc", "hd"),
    }


def test_collecting_swaps_the_reservation_for_the_real_cost(
    research: duckdb.DuckDBPyConnection,
) -> None:
    usage = TokenUsage(1_000, 500, 0, 0)
    records = [
        JudgementRecord(
            "id1",
            SUCCEEDED,
            relation="a_implies_b",
            confidence=0.9,
            evidence_ok=True,
            response_json="{}",
            usage=usage,
            cost=Micros(7_000),
        )
    ]
    record_results(research, "batch1", records, NOW)

    assert uncollected_batches(research) == []
    assert committed_spend(research) == 7_000
    assert load_judgements(research, "claude-opus-5-5", "v1") == [
        StoredJudgement("kalshi:A", "polymarket:B", "ha", "hb", "a_implies_b", 0.9, True)
    ]
    # id2 never came back: marked failed and free, so it can be sent again.
    assert judged_pairs(research, "claude-opus-5-5", "v1") == {
        ("kalshi:A", "polymarket:B", "ha", "hb")
    }


def test_failed_requests_can_be_retried(research: duckdb.DuckDBPyConnection) -> None:
    records = [JudgementRecord("id1", FAILED, error="overloaded"), JudgementRecord("id2", FAILED)]
    record_results(research, "batch1", records, NOW)
    assert judged_pairs(research, "claude-opus-5-5", "v1") == set()
    assert committed_spend(research) == 0


def test_cache_is_keyed_by_model_and_prompt_version(research: duckdb.DuckDBPyConnection) -> None:
    assert judged_pairs(research, "claude-opus-5-5", "v2") == set()
    assert judged_pairs(research, "claude-sonnet-5-5", "v1") == set()
