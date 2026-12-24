"""The coherence engine: the probabilities closest to the quotes that obey every link.

Each market's quote says its probability lies between its bid and its ask (``prices``). The
links say how probabilities relate (``constraints``). Usually some quotes cannot all hold at
once: a field of nominees whose bids sum past 100%, or a title market bid above the ask of
the final it implies. The engine finds probabilities q that obey every link and leave the
quoted ranges as little as possible:

    minimise   sum_i KL(q_i || r_i)
    subject to every link and group constraint,
               bid_i <= r_i <= ask_i,   0 < q_i < 1,

where KL(q || r) = q log(q / r) + (1 - q) log((1 - q) / (1 - r)) is the Kullback-Leibler
divergence between two coins.

* r_i is the nearest probability market i accepts, so the first sum is zero whenever q stays
  inside every range. Its value at the optimum is the **incoherence**: how far the quotes
  are from any coherent set of probabilities.
* KL rather than squared distance because odds matter more near 0 and 1: moving 1c to 2c
  doubles a market's odds, moving 50c to 51c barely changes them.
* Many answers are often equally coherent (any point inside overlapping ranges). A second
  solve keeps that coherence and picks the answer with the least KL from the midpoints, so
  every market gets a single fair price.

Incoherence above zero has a concrete meaning. If no coherent q fits inside every range,
Farkas' lemma gives a bundle of trades at the quoted bids and asks that pays at least what it
costs in every outcome the links allow: an arbitrage before fees. The engine is the
continuous version of the pair and group checks; incoherence measures how far the quotes
are from offering a riskless bundle.

The problem is convex (KL is jointly convex in q and r, the constraints are linear), so its
answer is unique. It is solved with Clarabel, an interior-point solver for exactly this kind
of problem, which proves the optimum rather than just stopping near it. All components are
solved in one problem; markets in different components never interact, so the answer is the
same as solving them one by one.
"""

import hashlib
import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import cvxpy as cp
import numpy as np
import scipy.sparse as sparse

from marlowe.graph.constraints import Constraint
from marlowe.graph.prices import EDGE, QuotedRange

logger = logging.getLogger(__name__)

FEASIBILITY_TOLERANCE = 1e-6  # a solution may break a constraint by at most this much
# Tried in order until one proves optimality. Tolerances of 1e-7 are a thousand times finer
# than the finest tick (0.01c, 1e-4); tighter ones only made the fallbacks stall.
SOLVERS: tuple[tuple[str, dict[str, object]], ...] = (
    ("CLARABEL", {}),
    ("CLARABEL", {"tol_gap_abs": 1e-7, "tol_gap_rel": 1e-7, "tol_feas": 1e-7, "max_iter": 500}),
    ("SCS", {"eps": 1e-7, "max_iters": 20_000}),
)
# Interior-point answers land a hair from the exact optimum; incoherence below this is
# round-off (about 0.001c of price), reported as exactly coherent.
INCOHERENCE_FLOOR = 1e-8


@dataclass(frozen=True)
class FairPrice:
    market_id: str
    bid: float
    ask: float
    fair: float
    component_id: str

    @property
    def midpoint(self) -> float:
        return (self.bid + self.ask) / 2

    @property
    def shift(self) -> float:
        """How far the graph moves this market from its midpoint (fair minus midpoint)."""
        return self.fair - self.midpoint

    @property
    def outside(self) -> float:
        """How far the fair price lies beyond the quoted range; 0 inside it."""
        return max(self.bid - self.fair, self.fair - self.ask, 0.0)


@dataclass(frozen=True)
class ComponentResult:
    component_id: str
    market_ids: tuple[str, ...]
    constraint_count: int
    incoherence: float  # KL from the quoted ranges: 0 when some coherent q fits every quote


@dataclass(frozen=True)
class CoherenceResult:
    prices: list[FairPrice]
    components: list[ComponentResult]
    solved: bool


def binary_kl(q: float, p: float) -> float:
    """KL divergence of a coin with chance q from one with chance p."""
    return float(q * np.log(q / p) + (1 - q) * np.log((1 - q) / (1 - p)))


def connected_components(constraints: Sequence[Constraint]) -> list[list[Constraint]]:
    """Group constraints whose markets are linked, directly or through other markets."""
    parent: dict[str, str] = {}

    def root(market: str) -> str:
        parent.setdefault(market, market)
        while parent[market] != market:
            parent[market] = parent[parent[market]]  # path halving keeps the trees shallow
            market = parent[market]
        return market

    for constraint in constraints:
        first, *rest = constraint.market_ids
        for market in rest:
            parent[root(market)] = root(first)
    grouped: dict[str, list[Constraint]] = {}
    for constraint in constraints:
        grouped.setdefault(root(constraint.market_ids[0]), []).append(constraint)
    return list(grouped.values())


def _component_id(market_ids: Sequence[str]) -> str:
    return hashlib.sha256("|".join(sorted(market_ids)).encode("utf-8")).hexdigest()[:16]


def _matrix(
    constraints: Sequence[Constraint], index: Mapping[str, int]
) -> tuple[sparse.csr_matrix, np.ndarray]:
    """The constraints as ``A @ q <= b``, sparse: most links touch two markets."""
    rows, columns, values = [], [], []
    for row, constraint in enumerate(constraints):
        for market, coefficient in constraint.terms:
            rows.append(row)
            columns.append(index[market])
            values.append(coefficient)
    a = sparse.csr_matrix((values, (rows, columns)), shape=(len(constraints), len(index)))
    return a, np.array([constraint.bound for constraint in constraints], dtype=float)


def _kl(q: cp.Expression, r: cp.Expression | np.ndarray) -> cp.Expression:
    return cp.rel_entr(q, r) + cp.rel_entr(1 - q, 1 - r)


def _solve(problem: cp.Problem, size: int) -> float | None:
    """Solve and return the optimal value; None (logged) unless a solver proves optimality.

    Clarabel first, then Clarabel with looser tolerances; on the rare scan where both lose
    precision, SCS (a first-order conic solver, slower to converge but harder to derail)
    gets a last try, capped so a stubborn scan costs seconds, not minutes.
    """
    for solver, options in SOLVERS:
        try:
            problem.solve(solver=solver, **options)
        except cp.error.SolverError:
            continue
        if problem.status == cp.OPTIMAL:
            return float(problem.value)
    logger.warning("Coherence solve on %d markets failed (%s)", size, problem.status)
    return None


def solve_fair_prices(
    constraints: Sequence[Constraint], quotes: Mapping[str, QuotedRange]
) -> dict[str, float] | None:
    """Coherent probabilities for every market in ``constraints``; None if the solve failed.

    Markets without a quote take part as free variables: they can absorb a constraint (in
    A -> B -> C an unquoted B just sits between A and C) but have no range to leave.
    """
    markets = sorted({market for constraint in constraints for market in constraint.market_ids})
    index = {market: position for position, market in enumerate(markets)}
    a, b = _matrix(constraints, index)
    quoted = [position for position, market in enumerate(markets) if market in quotes]
    bid = np.array([quotes[markets[i]].bid for i in quoted])
    ask = np.array([quotes[markets[i]].ask for i in quoted])

    q = cp.Variable(len(markets))
    nearest = cp.Variable(len(quoted))  # r: the nearest probability each market accepts
    links_hold = [a @ q <= b, q >= EDGE, q <= 1 - EDGE]
    # Stage 1: be as coherent as the quotes allow.
    stage_one = cp.Problem(
        cp.Minimize(cp.sum(_kl(q[quoted], nearest))),
        [*links_hold, nearest >= bid, nearest <= ask],
    )
    if _solve(stage_one, len(markets)) is None or q.value is None:
        return None
    # Stage 2: let each market move anywhere between its own range and where stage 1 put it.
    # No market ends further outside its range, so no coherence is given back, and among
    # those answers take the one nearest the midpoints.
    pushed = q.value[quoted]
    low, high = np.minimum(bid, pushed), np.maximum(ask, pushed)
    stage_two = cp.Problem(
        cp.Minimize(cp.sum(_kl(q[quoted], (bid + ask) / 2))),
        [*links_hold, q[quoted] >= low, q[quoted] <= high],
    )
    if _solve(stage_two, len(markets)) is None or q.value is None:
        return None
    fair = np.clip(q.value, EDGE, 1 - EDGE)
    worst = float(np.max(a @ fair - b)) if len(b) else 0.0
    if worst > FEASIBILITY_TOLERANCE:
        logger.warning("Coherence solve broke a link by %.2e; discarded", worst)
        return None
    return dict(zip(markets, fair.tolist(), strict=True))


def _range_penalty(fair: float, quote: QuotedRange) -> float:
    """KL from the nearest probability inside the quoted range: the incoherence it adds."""
    nearest = min(max(fair, quote.bid), quote.ask)
    return binary_kl(fair, nearest)


def coherent_prices(
    constraints: Sequence[Constraint], quotes: Mapping[str, QuotedRange]
) -> CoherenceResult:
    """Fair prices for every quoted market that some link constrains, with incoherence.

    Constraints among markets with no quote at all are dropped first: they carry no
    information and would only add free variables.
    """
    constraints = [c for c in constraints if any(market in quotes for market in c.market_ids)]
    fair = solve_fair_prices(constraints, quotes) if constraints else {}
    if fair is None:
        return CoherenceResult([], [], solved=False)
    prices: list[FairPrice] = []
    components: list[ComponentResult] = []
    for component in connected_components(constraints):
        markets = sorted({market for c in component for market in c.market_ids})
        component_id = _component_id(markets)
        quoted = [market for market in markets if market in quotes]
        for market in quoted:
            quote = quotes[market]
            prices.append(FairPrice(market, quote.bid, quote.ask, fair[market], component_id))
        incoherence = sum(_range_penalty(fair[market], quotes[market]) for market in quoted)
        incoherence = incoherence if incoherence >= INCOHERENCE_FLOOR else 0.0
        components.append(
            ComponentResult(component_id, tuple(markets), len(component), incoherence)
        )
    return CoherenceResult(prices, components, solved=True)
