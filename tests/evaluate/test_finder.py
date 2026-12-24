from datetime import UTC, datetime

import pytest
from hypothesis import given
from hypothesis import strategies as st

from marlowe.evaluate.finder import (
    Rate,
    accepted_relation,
    confusion,
    score_finder,
    wilson_interval,
)
from marlowe.links.pair_relation import PairRelation
from marlowe.store.labels import Label
from marlowe.store.model_judgements import StoredJudgement

NOW = datetime(2026, 12, 22, tzinfo=UTC)


def _label(pair: str, relation: PairRelation, rules: str = "r") -> Label:
    return Label(f"k:{pair}", f"p:{pair}", rules, rules, relation, "human", NOW)


def _judged(
    pair: str, relation: str, confidence: float = 0.9, ok: bool = True, rules: str = "r"
) -> StoredJudgement:
    return StoredJudgement(f"k:{pair}", f"p:{pair}", rules, rules, relation, confidence, ok)


def test_wilson_interval_matches_a_worked_value() -> None:
    # 8 of 10: the Wilson 95% interval is about (0.490, 0.943).
    low, high = wilson_interval(8, 10) or (0, 0)
    assert low == pytest.approx(0.4902, abs=1e-3)
    assert high == pytest.approx(0.9433, abs=1e-3)


@given(st.integers(0, 500), st.integers(1, 500))
def test_wilson_interval_contains_the_observed_rate(hits: int, trials: int) -> None:
    hits = min(hits, trials)
    low, high = wilson_interval(hits, trials) or (0, 0)
    assert 0 <= low <= hits / trials <= high <= 1


def test_no_trials_means_no_rate() -> None:
    assert Rate(0, 0).value is None
    assert Rate(0, 0).interval is None


def test_failed_evidence_or_low_confidence_reads_as_no_link() -> None:
    assert accepted_relation(_judged("a", "a_implies_b", ok=False), 0.5) is PairRelation.NONE
    assert accepted_relation(_judged("a", "a_implies_b", 0.4), 0.5) is PairRelation.NONE
    assert accepted_relation(_judged("a", "a_implies_b", 0.6), 0.5) is PairRelation.A_IMPLIES_B


def test_precision_and_recall_count_exact_relations_only() -> None:
    labels = [
        _label("right", PairRelation.A_IMPLIES_B),
        _label("reversed", PairRelation.A_IMPLIES_B),
        _label("missed", PairRelation.EXCLUDES),
        _label("false_alarm", PairRelation.NONE),
        _label("quiet", PairRelation.NONE),
    ]
    judgements = [
        _judged("right", "a_implies_b"),
        _judged("reversed", "b_implies_a"),  # wrong direction: wrong bundle, so wrong
        _judged("missed", "none"),
        _judged("false_alarm", "equivalent"),
        _judged("quiet", "none"),
    ]
    score = score_finder(labels, judgements, threshold=0.5)
    assert score.scored_pairs == 5
    assert (score.precision.hits, score.precision.trials) == (1, 3)
    assert (score.recall.hits, score.recall.trials) == (1, 3)


def test_raising_the_threshold_trades_recall_for_precision() -> None:
    labels = [_label("sure", PairRelation.EQUIVALENT), _label("shaky", PairRelation.NONE)]
    judgements = [_judged("sure", "equivalent", 0.95), _judged("shaky", "equivalent", 0.6)]
    loose = score_finder(labels, judgements, threshold=0.5)
    strict = score_finder(labels, judgements, threshold=0.9)
    assert loose.precision.value == 0.5
    assert strict.precision.value == 1.0
    assert loose.recall.value == strict.recall.value == 1.0


def test_only_pairs_judged_against_the_same_rules_count() -> None:
    labels = [_label("a", PairRelation.A_IMPLIES_B, rules="old")]
    judgements = [_judged("a", "a_implies_b", rules="new")]
    assert score_finder(labels, judgements, threshold=0.5).scored_pairs == 0


def test_unsure_labels_are_left_out() -> None:
    labels = [_label("a", PairRelation.UNSURE)]
    assert score_finder(labels, [_judged("a", "none")], threshold=0.5).scored_pairs == 0


def test_confusion_counts_raw_answers() -> None:
    labels = [_label("a", PairRelation.NONE), _label("b", PairRelation.NONE)]
    judgements = [_judged("a", "excludes", ok=False), _judged("b", "none")]
    assert confusion(labels, judgements) == {
        (PairRelation.NONE, PairRelation.EXCLUDES): 1,
        (PairRelation.NONE, PairRelation.NONE): 1,
    }
