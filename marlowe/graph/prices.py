"""What each market's quote says about its probability: a range, from its bid to its ask.

A market quoted 40c bid, 45c ask says "the chance is somewhere between 40% and 45%": nobody
will sell Yes below 45c or buy it above 40c. The coherence engine treats that whole range as
the market's view and charges only for moving a probability outside it. That matters most
for longshots, whose books are often one-sided (bid 1c, ask 5c): their midpoint, 3c,
overstates a chance the market only commits to as "at most 5%".

A side with no orders says nothing, so a missing bid leaves the range open down to 0 and a
missing ask leaves it open up to 1. Quotes are model inputs only, never trade prices.
"""

from dataclasses import dataclass

from marlowe.market_data import Snapshot
from marlowe.money import SCALE

# Probabilities are kept inside [EDGE, 1 - EDGE]: the KL divergence is infinite at 0 and 1, and
# much closer than this the solver loses precision. 0.01c is the finest tick either venue
# quotes (Kalshi, near 0 and 1), so no real quote is cut off.
EDGE = 1e-4


@dataclass(frozen=True)
class QuotedRange:
    """The probabilities a market's top of book allows, ``bid <= p <= ask``."""

    market_id: str
    bid: float
    ask: float

    @property
    def midpoint(self) -> float:
        return (self.bid + self.ask) / 2


def quoted_range(snapshot: Snapshot) -> QuotedRange | None:
    """The Yes bid-to-ask range; None if the Yes book is empty on both sides."""
    if snapshot.yes_bid is None and snapshot.yes_ask is None:
        return None
    bid = snapshot.yes_bid.price / SCALE if snapshot.yes_bid else 0.0
    ask = snapshot.yes_ask.price / SCALE if snapshot.yes_ask else 1.0
    low, high = sorted((bid, ask))  # a crossed book still bounds the price between the two
    return QuotedRange(snapshot.market_id, max(low, EDGE), min(high, 1 - EDGE))
