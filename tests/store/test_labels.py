from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

from marlowe.links.pair_relation import PairRelation
from marlowe.store.db import connect_research
from marlowe.store.labels import Label, load_labels, save_label

LABEL = Label(
    "kalshi:A",
    "polymarket:B",
    "hash-a",
    "hash-b",
    PairRelation.A_IMPLIES_B,
    "human",
    datetime(2026, 12, 22, 18, 0, tzinfo=UTC),
    note="title implies final",
)


def test_labels_round_trip(tmp_path: Path) -> None:
    research = connect_research(tmp_path / "research.duckdb")
    save_label(research, LABEL)
    assert load_labels(research) == [LABEL]


def test_relabeling_a_pair_replaces_the_answer(tmp_path: Path) -> None:
    research = connect_research(tmp_path / "research.duckdb")
    save_label(research, LABEL)
    save_label(research, replace(LABEL, relation=PairRelation.NONE, note=None))
    assert [label.relation for label in load_labels(research)] == [PairRelation.NONE]


def test_only_the_requested_labeler(tmp_path: Path) -> None:
    research = connect_research(tmp_path / "research.duckdb")
    save_label(research, replace(LABEL, labeler="model"))
    assert load_labels(research) == []
