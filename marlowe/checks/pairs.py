"""Closed-form price check for one linked pair of markets.

A link says some outcomes cannot happen together. Buying the right two legs then pays at least
$1 in every outcome that *can* happen, so if the legs cost less than $1 after fees, the gap is
locked in:

* **A implies B**: buy B Yes and A No. If A happens, B happens, so B Yes pays; if A does not,
  A No pays. Edge per share = $1 - ask(B Yes) - ask(A No).
* **A excludes B**: buy A No and B No. At most one is Yes, so at least one No pays.
  Edge per share = $1 - ask(A No) - ask(B No).

The bundle can only be as large as the thinner ask. Cost is rounded up and fees are each
venue's own, so the reported edge is never better than what could really have been traded.
"""

from dataclasses import dataclass
from enum import StrEnum

from marlowe.checks.fees import taker_fee
from marlowe.links.link import Link, Relation
from marlowe.market_data import Market, PriceLevel, Snapshot
from marlowe.money import ONE_DOLLAR, SCALE, Micros, MicroShares


class Outcome(StrEnum):
    YES = "yes"
    NO = "no"


@dataclass(frozen=True)
class Leg:
    """One purchase in a bundle: an outcome of a market, at its ask, for the bundle size."""

    market_id: str
    outcome: Outcome
    price: Micros
    available: MicroShares  # size resting at the ask
    cost: Micros
    fee: Micros


@dataclass(frozen=True)
class PairCheck:
    """The two-leg bundle a link calls for, priced at the asks of one snapshot."""

    link_id: str
    legs: tuple[Leg, Leg]
    size: MicroShares  # shares of each leg: the smaller ask size
    guaranteed_payout: Micros  # $1 per share, the least the bundle pays in any outcome
    gross_edge_per_share: Micros  # $1 - sum of ask prices, before fees
    net_edge: Micros  # guaranteed payout - cost - fees, for the whole bundle

    @property
    def total_cost(self) -> Micros:
        return Micros(sum(leg.cost for leg in self.legs))

    @property
    def total_fees(self) -> Micros:
        return Micros(sum(leg.fee for leg in self.legs))

    @property
    def net_edge_per_share(self) -> Micros:
        """Net edge divided over the bundle, rounded down (toward the conservative side)."""
        return Micros(self.net_edge * SCALE // self.size)

    def is_flagged(self, buffer: Micros, min_size: MicroShares) -> bool:
        """Worth recording as tradable: net edge per share above the buffer, at real size."""
        return self.size >= min_size and self.net_edge_per_share > buffer


def bundle_outcomes(relation: Relation) -> tuple[Outcome, Outcome]:
    """Which outcome to buy on market A and on market B for a link of this relation."""
    match relation:
        case Relation.IMPLIES:
            return Outcome.NO, Outcome.YES
        case Relation.EXCLUDES:
            return Outcome.NO, Outcome.NO


def _ask(snapshot: Snapshot, outcome: Outcome) -> PriceLevel | None:
    return snapshot.yes_ask if outcome is Outcome.YES else snapshot.no_ask


def _cost(price: Micros, size: MicroShares) -> Micros:
    """Price times size in micro-dollars, rounded up when it falls between two micros."""
    return Micros(-(-price * size // SCALE))


def _leg(market: Market, outcome: Outcome, ask: PriceLevel, size: MicroShares) -> Leg:
    return Leg(
        market_id=market.id,
        outcome=outcome,
        price=ask.price,
        available=ask.size,
        cost=_cost(ask.price, size),
        fee=taker_fee(market, ask.price, size),
    )


def gross_edge_per_share(
    relation: Relation, snapshot_a: Snapshot, snapshot_b: Snapshot
) -> Micros | None:
    """$1 minus the two asks the bundle needs, before fees; None if either ask is missing.

    Cheap enough to run on every link every scan. Fees and size only lower the edge, so a
    pair with no gross edge can be skipped without the full ``check_pair``.
    """
    outcome_a, outcome_b = bundle_outcomes(relation)
    ask_a, ask_b = _ask(snapshot_a, outcome_a), _ask(snapshot_b, outcome_b)
    if ask_a is None or ask_b is None:
        return None
    return Micros(ONE_DOLLAR - ask_a.price - ask_b.price)


def check_pair(
    link: Link,
    market_a: Market,
    market_b: Market,
    snapshot_a: Snapshot,
    snapshot_b: Snapshot,
) -> PairCheck | None:
    """Price the bundle ``link`` calls for; None if either leg has no ask to buy from."""
    outcome_a, outcome_b = bundle_outcomes(link.relation)
    ask_a, ask_b = _ask(snapshot_a, outcome_a), _ask(snapshot_b, outcome_b)
    if ask_a is None or ask_b is None:
        return None
    size = MicroShares(min(ask_a.size, ask_b.size))
    if size == 0:
        return None
    legs = (_leg(market_a, outcome_a, ask_a, size), _leg(market_b, outcome_b, ask_b, size))
    payout = Micros(ONE_DOLLAR * size // SCALE)
    return PairCheck(
        link_id=link.id,
        legs=legs,
        size=size,
        guaranteed_payout=payout,
        gross_edge_per_share=Micros(ONE_DOLLAR - ask_a.price - ask_b.price),
        net_edge=Micros(payout - sum(leg.cost + leg.fee for leg in legs)),
    )
