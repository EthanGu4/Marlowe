from collections.abc import Sequence

import pytest

from marlowe.links.pair_relation import PairRelation
from marlowe.market_data import Venue
from marlowe.ml.nli import NliScores, judge_pairs, judge_relation, market_text
from tests.factories import make_market

STRONG = NliScores(entailment=0.9, contradiction=0.05)
WEAK = NliScores(entailment=0.2, contradiction=0.1)
CLASH = NliScores(entailment=0.05, contradiction=0.8)


@pytest.mark.parametrize(
    ("forward", "backward", "relation", "confidence"),
    [
        (STRONG, NliScores(0.7, 0.1), PairRelation.EQUIVALENT, 0.7),
        (STRONG, WEAK, PairRelation.A_IMPLIES_B, 0.9),
        (WEAK, STRONG, PairRelation.B_IMPLIES_A, 0.9),
        (WEAK, CLASH, PairRelation.EXCLUDES, 0.8),
        (WEAK, NliScores(0.3, 0.2), PairRelation.NONE, 0.7),
    ],
)
def test_relation_from_both_directions(
    forward: NliScores, backward: NliScores, relation: PairRelation, confidence: float
) -> None:
    assert judge_relation(forward, backward, threshold=0.5) == (
        relation,
        pytest.approx(confidence),
    )


def test_entailment_outranks_contradiction() -> None:
    # A one-way implication with a noisy contradiction score the other way is still a link.
    assert judge_relation(STRONG, CLASH, threshold=0.5)[0] is PairRelation.A_IMPLIES_B


class FakeNli:
    model_name = "fake-nli"

    def __init__(self) -> None:
        self.seen: list[tuple[str, str]] = []

    def score(self, pairs: Sequence[tuple[str, str]]) -> list[NliScores]:
        self.seen.extend(pairs)
        return [STRONG if premise.startswith("Title") else WEAK for premise, _ in pairs]


def test_judges_both_directions_in_one_pass() -> None:
    title = make_market(id="kalshi:T", question="Title?", rules_text="Lakers win the title.")
    final = make_market(
        id="polymarket:F", venue=Venue.POLYMARKET, question="Final?", rules_text="Reach final."
    )
    model = FakeNli()
    assert judge_pairs([(title, final)], model, threshold=0.5) == [
        (PairRelation.A_IMPLIES_B, pytest.approx(0.9))
    ]
    assert model.seen == [
        (market_text(title), market_text(final)),
        (market_text(final), market_text(title)),
    ]
