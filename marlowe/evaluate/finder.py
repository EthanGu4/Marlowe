"""How good is a link finder? Precision and recall against the hand labels.

A judgement is scored only where a person labeled the same pair against the same rules (both
rules hashes match); pairs the person marked unsure are left out. The finder's answer counts
as a link only if its confidence clears the threshold and any rules text it quoted is really
there; otherwise it is read as "no link", which is what the paper desk would do with it.

A link is right only if the relation matches exactly, direction included: calling
"A implies B" as "B implies A" would buy the wrong bundle, so it is counted as wrong.

With a couple of hundred labels the uncertainty is large, so every rate comes with a 95%
Wilson interval, which behaves well near 0 and 1 and at small counts.
"""

import math
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass

from marlowe.links.pair_relation import PairRelation
from marlowe.store.labels import Label
from marlowe.store.model_judgements import StoredJudgement

Z_95 = 1.959964  # two-sided 95% normal quantile


@dataclass(frozen=True)
class Rate:
    """``hits`` out of ``trials``, with a 95% Wilson interval; None when there were no trials."""

    hits: int
    trials: int

    @property
    def value(self) -> float | None:
        return self.hits / self.trials if self.trials else None

    @property
    def interval(self) -> tuple[float, float] | None:
        return wilson_interval(self.hits, self.trials)


@dataclass(frozen=True)
class FinderScore:
    """The finder's precision and recall at one confidence threshold."""

    threshold: float
    scored_pairs: int
    precision: Rate  # of the links it claimed, how many were right
    recall: Rate  # of the real links, how many it found exactly


def wilson_interval(hits: int, trials: int, z: float = Z_95) -> tuple[float, float] | None:
    """The Wilson score interval for a binomial proportion."""
    if trials == 0:
        return None
    share = hits / trials
    denominator = 1 + z * z / trials
    centre = (share + z * z / (2 * trials)) / denominator
    half_width = z * math.sqrt(share * (1 - share) / trials + z * z / (4 * trials**2)) / denominator
    # At 0 or all hits the bound is exactly 0 or 1; set it, since rounding can miss by 1e-16.
    low = 0.0 if hits == 0 else max(0.0, centre - half_width)
    high = 1.0 if hits == trials else min(1.0, centre + half_width)
    return low, high


def accepted_relation(judgement: StoredJudgement, threshold: float) -> PairRelation:
    """What the pipeline would act on: the claimed relation, or none if it fails a check."""
    if not judgement.evidence_ok or judgement.confidence < threshold:
        return PairRelation.NONE
    return PairRelation(judgement.relation)


def matched_pairs(
    labels: Sequence[Label], judgements: Sequence[StoredJudgement]
) -> list[tuple[Label, StoredJudgement]]:
    """Each usable hand label with the judgement made against the same rules."""
    by_key = {(j.market_a, j.market_b, j.rules_hash_a, j.rules_hash_b): j for j in judgements}
    pairs = []
    for label in labels:
        if label.relation is PairRelation.UNSURE:
            continue
        judgement = by_key.get(
            (label.market_a, label.market_b, label.rules_hash_a, label.rules_hash_b)
        )
        if judgement is not None:
            pairs.append((label, judgement))
    return pairs


def score_finder(
    labels: Sequence[Label], judgements: Sequence[StoredJudgement], threshold: float
) -> FinderScore:
    """Precision and recall of accepted links at ``threshold``."""
    pairs = matched_pairs(labels, judgements)
    claimed = correct_claims = real = found = 0
    for label, judgement in pairs:
        predicted = accepted_relation(judgement, threshold)
        if predicted.is_link:
            claimed += 1
            correct_claims += predicted is label.relation
        if label.relation.is_link:
            real += 1
            found += predicted is label.relation
    return FinderScore(threshold, len(pairs), Rate(correct_claims, claimed), Rate(found, real))


def confusion(
    labels: Sequence[Label], judgements: Sequence[StoredJudgement]
) -> Counter[tuple[PairRelation, PairRelation]]:
    """(human relation, finder's raw relation) counts, before any threshold or evidence check."""
    return Counter(
        (label.relation, PairRelation(judgement.relation))
        for label, judgement in matched_pairs(labels, judgements)
    )
