"""What each market's quote says about its probability, and how much to trust it.

The coherence engine needs one probability per market. The midpoint of the best Yes bid and
ask is the usual estimate; it is a model input only, never a price anyone could trade at, so
rule 4 (executable prices for trades) still holds wherever the paper desk is involved.

A tight spread means traders agree closely and the quote is hard to argue with; a wide one
means the market barely knows. So each market's weight is ``1 / (spread + floor)``: a market
quoted 49c/51c counts about seven times as much as one quoted 40c/60c. The floor stops a
locked or crossed book from getting unbounded weight.
"""

from dataclasses import dataclass

from marlowe.market_data import Snapshot
from marlowe.money import SCALE

SPREAD_FLOOR = 0.01  # dollars; one cent
EDGE = 1e-6  # probabilities are kept strictly inside (0, 1), where the logit is finite


@dataclass(frozen=True)
class QuotedProbability:
    market_id: str
    probability: float
    weight: float


def quoted_probability(snapshot: Snapshot) -> QuotedProbability | None:
    """The Yes midpoint and its weight; None without both a Yes bid and a Yes ask."""
    if snapshot.yes_bid is None or snapshot.yes_ask is None:
        return None
    bid = snapshot.yes_bid.price / SCALE
    ask = snapshot.yes_ask.price / SCALE
    middle = min(max((bid + ask) / 2, EDGE), 1 - EDGE)
    spread = max(ask - bid, 0.0)
    return QuotedProbability(snapshot.market_id, middle, 1.0 / (spread + SPREAD_FLOOR))
