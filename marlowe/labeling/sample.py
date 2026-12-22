"""Which candidate pairs a person labels, so the labels make a fair answer key.

The sample is drawn uniformly from the front of the candidate queue, the same pairs the LLM is
asked to judge, so precision and recall measured on it hold for what the finder actually sees.
A fixed seed makes the order repeatable: quitting and coming back continues the same sample.
"""

import random
from collections.abc import Collection, Sequence

from marlowe.links.candidates import CandidatePair


def label_queue(
    candidates: Sequence[CandidatePair],
    labeled: Collection[tuple[str, str]],
    *,
    pool_size: int,
    target: int,
    seed: int,
) -> list[CandidatePair]:
    """The pairs still to label, in order, until ``target`` labels exist in the pool."""
    pool = list(candidates[:pool_size])
    random.Random(seed).shuffle(pool)
    done = sum((pair.market_a, pair.market_b) in labeled for pair in pool)
    remaining = [pair for pair in pool if (pair.market_a, pair.market_b) not in labeled]
    return remaining[: max(target - done, 0)]
