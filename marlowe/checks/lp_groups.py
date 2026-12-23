"""Price check for a link group, by linear program.

Each market in a group offers two things to buy: its Yes at the Yes ask and its No at the No
ask. A **bundle** buys ``x_j`` shares of each instrument ``j``. In outcome ``s`` of the group,
instrument ``j`` pays $1 per share if it wins there (``A[s][j] = 1``) and nothing otherwise.
The cheapest bundle that pays at least $1 in every outcome solves

    minimise  c^T x   subject to  A x >= 1,  x >= 0

with ``c`` the asks. If that minimum is below $1, the bundle is a locked-in gain. For a pair
this reduces to the closed form in ``pairs.py``; for a group the best bundle can mix several
markets in fractional amounts (three Nos at half a share each, for example), which is why a
solver is needed.

Fees are not linear (each order's fee is rounded), so the check runs in three steps:

1. **Gross:** solve with ``c`` = the asks. A minimum below $1 is a violation; the gap is the
   gross edge, before fees.
2. **Net:** solve again with each ask plus its fee for one share, so the bundle chosen is the
   best one after fees.
3. **Exact pricing:** scale that bundle up to the sizes on offer, round every leg down to
   whole micro-shares, then price it with the venues' own fee rounding. The guaranteed payout
   is recomputed from the rounded shares in every outcome, so it is exact, not the solver's
   floating-point estimate.
"""

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction

import numpy as np
from scipy.optimize import linprog

from marlowe.checks.fees import taker_fee
from marlowe.checks.pairs import Leg, Outcome
from marlowe.links.groups import LinkGroup
from marlowe.market_data import Market, PriceLevel, Snapshot
from marlowe.money import SCALE, Micros, MicroShares, cost_of_shares

# Solver weights come back as floats. Optimal bundles for 0/1 payoff matrices have small
# denominators (1/2, 1/3 ...), so they are snapped to nearby fractions; the exact payout check
# after rounding makes any leftover error harmless.
MAX_WEIGHT_DENOMINATOR = 1_000
ONE_SHARE = MicroShares(SCALE)


@dataclass(frozen=True)
class Instrument:
    """One thing a group lets you buy: an outcome of one of its markets, at its ask."""

    market: Market
    outcome: Outcome
    ask: PriceLevel
    pays: tuple[bool, ...]  # pays[s]: does it pay $1 a share in group outcome s?


@dataclass(frozen=True)
class GroupCheck:
    """The bundle a group calls for, priced at the asks of one snapshot.

    ``size`` is the guaranteed payout in shares: the bundle pays at least ``size`` dollars'
    worth of $1 shares in every outcome. Per-share edges are per $1 of guaranteed payout, the
    same meaning as for a pair.
    """

    group_id: str
    legs: tuple[Leg, ...]
    size: MicroShares
    guaranteed_payout: Micros
    gross_edge_per_share: Micros  # $1 - cheapest bundle's cost, before fees
    net_edge: Micros  # guaranteed payout - cost - fees, for the whole bundle

    @property
    def subject_id(self) -> str:
        return self.group_id

    @property
    def total_cost(self) -> Micros:
        return Micros(sum(leg.cost for leg in self.legs))

    @property
    def total_fees(self) -> Micros:
        return Micros(sum(leg.fee for leg in self.legs))

    @property
    def net_edge_per_share(self) -> Micros:
        """Net edge per $1 of guaranteed payout, rounded down."""
        return Micros(self.net_edge * SCALE // self.size)

    def is_flagged(self, buffer: Micros, min_size: MicroShares) -> bool:
        """Worth recording as tradable: net edge per share above the buffer, at real size."""
        return self.size >= min_size and self.net_edge_per_share > buffer


def group_instruments(
    group: LinkGroup, markets: Mapping[str, Market], snapshots: Mapping[str, Snapshot]
) -> list[Instrument]:
    """Every outcome of every member market that has an ask to buy from."""
    instruments = []
    for column, market_id in enumerate(group.market_ids):
        snapshot = snapshots.get(market_id)
        if snapshot is None:
            continue
        yes = tuple(row[column] for row in group.outcomes)
        for outcome, ask, pays in (
            (Outcome.YES, snapshot.yes_ask, yes),
            (Outcome.NO, snapshot.no_ask, tuple(not won for won in yes)),
        ):
            if ask is not None and ask.size > 0:
                instruments.append(Instrument(markets[market_id], outcome, ask, pays))
    return instruments


def cheapest_cover(
    instruments: Sequence[Instrument], unit_costs: Sequence[Fraction]
) -> list[Fraction] | None:
    """Shares of each instrument in the cheapest bundle paying >= $1 in every outcome.

    ``unit_costs`` are dollars per share. Returns None when no bundle covers every outcome.
    The weights are snapped to fractions and rescaled so the bundle's worst outcome pays
    exactly $1, which keeps the guarantee exact rather than approximately >= 1.
    """
    if not instruments:
        return None
    payoffs = np.array([instrument.pays for instrument in instruments], dtype=float).T
    result = linprog(
        c=[float(cost) for cost in unit_costs],
        A_ub=-payoffs,  # A x >= 1, written as -A x <= -1 for linprog
        b_ub=-np.ones(payoffs.shape[0]),
        bounds=(0, None),
        method="highs",
    )
    if result.status != 0:
        return None
    weights = [Fraction(float(x)).limit_denominator(MAX_WEIGHT_DENOMINATOR) for x in result.x]
    worst = min(_payout(instruments, weights, outcome) for outcome in range(payoffs.shape[0]))
    if worst <= 0:
        return None
    return [weight / worst for weight in weights]


def _payout(
    instruments: Sequence[Instrument], amounts: Sequence[Fraction], outcome: int
) -> Fraction:
    """What the bundle pays in one outcome, in shares of $1 (the unit of ``amounts``)."""
    paid = zip(instruments, amounts, strict=True)
    return sum((amount for instrument, amount in paid if instrument.pays[outcome]), Fraction(0))


def _fee_per_share(instrument: Instrument) -> Fraction:
    """Fee for buying one share, in dollars: the linear stand-in used to choose the bundle."""
    return Fraction(taker_fee(instrument.market, instrument.ask.price, ONE_SHARE), SCALE)


def _price_bundle(
    group: LinkGroup, instruments: Sequence[Instrument], weights: Sequence[Fraction]
) -> tuple[list[Leg], Micros] | None:
    """Scale the bundle to the sizes on offer; return its legs and exact guaranteed payout."""
    used = [(i, w) for i, w in zip(instruments, weights, strict=True) if w > 0]
    # How many $1 payouts the thinnest leg allows, given how much of it each payout needs.
    units = min(Fraction(instrument.ask.size) / weight for instrument, weight in used)
    shares = [MicroShares(int(weight * units)) for _, weight in used]  # rounded down
    bundle = [instrument for instrument, _ in used]
    exact = [Fraction(count) for count in shares]
    payout = int(min(_payout(bundle, exact, outcome) for outcome in range(len(group.outcomes))))
    if payout <= 0:
        return None
    legs = [
        Leg(
            market_id=instrument.market.id,
            outcome=instrument.outcome,
            price=instrument.ask.price,
            available=instrument.ask.size,
            shares=count,
            cost=cost_of_shares(instrument.ask.price, count),
            fee=taker_fee(instrument.market, instrument.ask.price, count),
        )
        for instrument, count in zip(bundle, shares, strict=True)
        if count > 0
    ]
    return legs, Micros(payout)  # each share pays $1, so micro-shares are micro-dollars


def check_group(
    group: LinkGroup, markets: Mapping[str, Market], snapshots: Mapping[str, Snapshot]
) -> GroupCheck | None:
    """The group's best bundle if its prices are inconsistent; None when they are consistent.

    Consistent means no bundle of the group's asks pays $1 in every outcome for under $1.
    """
    instruments = group_instruments(group, markets, snapshots)
    asks = [Fraction(instrument.ask.price, SCALE) for instrument in instruments]
    gross = cheapest_cover(instruments, asks)
    if gross is None:
        return None
    gross_cost = sum((w * ask for w, ask in zip(gross, asks, strict=True)), start=Fraction(0))
    gross_edge = Micros(math.floor((1 - gross_cost) * SCALE))
    if gross_edge <= 0:
        return None

    with_fees = [ask + _fee_per_share(i) for i, ask in zip(instruments, asks, strict=True)]
    net = cheapest_cover(instruments, with_fees)
    priced = _price_bundle(group, instruments, net) if net is not None else None
    if priced is None:
        return None
    legs, payout = priced
    return GroupCheck(
        group_id=group.id,
        legs=tuple(legs),
        size=MicroShares(payout),
        guaranteed_payout=payout,
        gross_edge_per_share=gross_edge,
        net_edge=Micros(payout - sum(leg.cost + leg.fee for leg in legs)),
    )
