from datetime import UTC, datetime
from pathlib import Path

from marlowe.links.pair_relation import PairRelation
from marlowe.store.db import connect_research
from marlowe.store.llm import StoredJudgement
from marlowe.store.model_judgements import (
    ModelJudgement,
    load_model_judgements,
    save_model_judgements,
)

NOW = datetime(2026, 12, 24, 9, 0, tzinfo=UTC)
JUDGEMENT = ModelJudgement("kalshi:A", "polymarket:B", "ha", "hb", PairRelation.EQUIVALENT, 0.8)


def test_round_trip_reads_as_a_checked_judgement(tmp_path: Path) -> None:
    research = connect_research(tmp_path / "research.duckdb")
    save_model_judgements(research, "nli", [JUDGEMENT], NOW)
    assert load_model_judgements(research, "nli") == [
        StoredJudgement("kalshi:A", "polymarket:B", "ha", "hb", "equivalent", 0.8, True)
    ]
    assert load_model_judgements(research, "other") == []


def test_judging_again_replaces_the_answer(tmp_path: Path) -> None:
    research = connect_research(tmp_path / "research.duckdb")
    save_model_judgements(research, "nli", [JUDGEMENT], NOW)
    again = ModelJudgement("kalshi:A", "polymarket:B", "ha", "hb", PairRelation.NONE, 0.6)
    save_model_judgements(research, "nli", [again], NOW)
    assert [j.relation for j in load_model_judgements(research, "nli")] == ["none"]
