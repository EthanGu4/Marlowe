"""A free, local link finder: a zero-shot natural language inference (NLI) model.

NLI models read a premise and a hypothesis and say whether the premise entails the hypothesis,
contradicts it, or neither. Read market A's text as the premise and B's as the hypothesis, and
"entails" is close to "A resolving Yes means B resolves Yes". Running both directions gives
the relation: entailment both ways is equivalence, one way is an implication, and contradiction
either way means the two cannot both be Yes.

It is a baseline, not a finder to trust: the model never saw prediction-market rules, reads at
most 512 tokens per pair (long rules are cut), and quotes no evidence. Scored against the hand
labels next to the LLM, it shows what the paid model buys.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from marlowe.links.pair_relation import PairRelation
from marlowe.market_data import Market


@dataclass(frozen=True)
class NliScores:
    """Probabilities the model gives one (premise, hypothesis) pair."""

    entailment: float
    contradiction: float


class NliModel(Protocol):
    @property
    def model_name(self) -> str: ...

    def score(self, pairs: Sequence[tuple[str, str]]) -> list[NliScores]: ...


class CrossEncoderNli:
    """A sentence-transformers NLI cross-encoder on the CPU, downloaded on first use."""

    def __init__(self, model_name: str, batch_size: int) -> None:
        # Imported here: it pulls in PyTorch, which takes seconds to load.
        from sentence_transformers import CrossEncoder

        self._model = CrossEncoder(model_name, device="cpu")
        self._model_name = model_name
        self._batch_size = batch_size
        labels = {name.lower(): index for index, name in self._model.config.id2label.items()}
        self._entailment = labels["entailment"]
        self._contradiction = labels["contradiction"]

    @property
    def model_name(self) -> str:
        return self._model_name

    def score(self, pairs: Sequence[tuple[str, str]]) -> list[NliScores]:
        probabilities = self._model.predict(
            list(pairs), batch_size=self._batch_size, apply_softmax=True, convert_to_numpy=True
        )
        return [
            NliScores(float(row[self._entailment]), float(row[self._contradiction]))
            for row in probabilities
        ]


def market_text(market: Market) -> str:
    """What the model reads for one market: the question, then the rules that settle it."""
    return f"{market.question}\n{market.rules_text}"


def judge_relation(
    forward: NliScores, backward: NliScores, threshold: float
) -> tuple[PairRelation, float]:
    """The relation and a confidence from NLI scores in both directions.

    ``forward`` reads A as the premise, ``backward`` reads B. Implication needs entailment above
    ``threshold``; exclusion needs contradiction above it in either direction. The confidence
    is the probability behind the chosen relation (the weaker one, for equivalence).
    """
    a_implies_b = forward.entailment >= threshold
    b_implies_a = backward.entailment >= threshold
    if a_implies_b and b_implies_a:
        return PairRelation.EQUIVALENT, min(forward.entailment, backward.entailment)
    if a_implies_b:
        return PairRelation.A_IMPLIES_B, forward.entailment
    if b_implies_a:
        return PairRelation.B_IMPLIES_A, backward.entailment
    contradiction = max(forward.contradiction, backward.contradiction)
    if contradiction >= threshold:
        return PairRelation.EXCLUDES, contradiction
    strongest = max(forward.entailment, backward.entailment, contradiction)
    return PairRelation.NONE, 1 - strongest


def judge_pairs(
    pairs: Sequence[tuple[Market, Market]], model: NliModel, threshold: float
) -> list[tuple[PairRelation, float]]:
    """Judge each (A, B) pair, scoring both directions in one pass through the model."""
    texts = [(market_text(a), market_text(b)) for a, b in pairs]
    scores = model.score(texts + [(b, a) for a, b in texts])
    forward, backward = scores[: len(texts)], scores[len(texts) :]
    return [judge_relation(f, b, threshold) for f, b in zip(forward, backward, strict=True)]
