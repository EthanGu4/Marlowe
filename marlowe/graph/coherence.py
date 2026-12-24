"""The coherence engine: the nearest set of probabilities that obeys every link.

Quoted prices p rarely satisfy every link at once: a nominee may trade above the chance of
winning the nomination's ladder rung below it, or a field of candidates may sum past 100%.
The engine finds the probabilities q closest to p that satisfy all the constraints:

    minimise   sum_i  w_i * KL(q_i || p_i)
    subject to every link and group constraint,  0 < q_i < 1,

where KL(q || p) = q log(q / p) + (1 - q) log((1 - q) / (1 - p)) is the Kullback-Leibler
divergence between two coins. KL rather than squared distance because probabilities near 0
and 1 carry more information: moving a 1c market to 2c doubles its odds, moving 50c to 51c
barely changes them, and KL charges for exactly that. The same projection is how a
combinatorial market maker removes arbitrage between related markets.

The problem is convex (KL is convex in q, the constraints are linear), so the answer is
unique and any local solver finds it. Its gradient is ``w_i * (logit(q_i) - logit(p_i))``,
which gives the intuition: two markets forced to be equal settle at the weighted average of
their log-odds, so the better-quoted market moves less.

Each connected component of the graph is solved on its own: markets that share no
constraint cannot affect each other. Markets that appear in a constraint but have no quote
take part as free variables (they can absorb a constraint) but get no fair price.
"""

import hashlib
import logging
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import numpy as np
from scipy.optimize import Bounds, minimize, nnls

from marlowe.graph.constraints import Constraint
from marlowe.graph.prices import EDGE, QuotedProbability

logger = logging.getLogger(__name__)

FEASIBILITY_TOLERANCE = 1e-7  # a solution may break a constraint by at most this much
SOLVER_ITERATIONS = 500
ACTIVE_TOLERANCE = 1e-7  # a constraint this close to its bound counts as tight
KKT_TOLERANCE = 1e-6  # relative imbalance allowed in the optimality check


@dataclass(frozen=True)
class FairPrice:
    market_id: str
    quoted: float
    fair: float
    weight: float
    component_id: str

    @property
    def shift(self) -> float:
        """How far the graph moves this market's probability (fair minus quoted)."""
        return self.fair - self.quoted


@dataclass(frozen=True)
class ComponentResult:
    component_id: str
    market_ids: tuple[str, ...]
    constraint_count: int
    incoherence: float  # the minimised weighted KL: 0 when the quotes already fit every link
    solved: bool


@dataclass(frozen=True)
class CoherenceResult:
    prices: list[FairPrice]
    components: list[ComponentResult]


def binary_kl(q: float, p: float) -> float:
    """KL divergence of a coin with chance q from one with chance p."""
    return q * math.log(q / p) + (1 - q) * math.log((1 - q) / (1 - p))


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
) -> tuple[np.ndarray, np.ndarray]:
    """The constraints as ``A @ q <= b``."""
    a = np.zeros((len(constraints), len(index)))
    for row, constraint in enumerate(constraints):
        for market, coefficient in constraint.terms:
            a[row, index[market]] += coefficient
    return a, np.array([constraint.bound for constraint in constraints], dtype=float)


def _logit(x: np.ndarray) -> np.ndarray:
    return np.log(x) - np.log1p(-x)


def is_optimal(q: np.ndarray, gradient: np.ndarray, a: np.ndarray, b: np.ndarray) -> bool:
    """Check the optimality (KKT) conditions of a convex problem at a feasible point.

    At the optimum, the pull of the objective (its gradient) is exactly balanced by the
    constraints that are tight there: ``gradient + A_tight^T @ multipliers = 0`` with every
    multiplier >= 0, where a market pinned at a bound counts as a tight constraint too. For a
    convex problem that balance is a proof of optimality. Non-negative least squares finds
    the best multipliers, and the point passes if they leave almost no imbalance. Each
    multiplier is also the constraint's "price": how much incoherence that link absorbs.
    """
    tight = a[a @ q - b > -ACTIVE_TOLERANCE]
    at_floor = np.eye(len(q))[q <= EDGE * 1.0001]
    at_ceiling = np.eye(len(q))[q >= (1 - EDGE) * 0.9999]
    pushes = np.vstack([tight, -at_floor, at_ceiling])
    if len(pushes) == 0:
        return bool(np.linalg.norm(gradient) <= KKT_TOLERANCE)
    _, imbalance = nnls(pushes.T, -gradient)
    return bool(imbalance <= KKT_TOLERANCE * max(1.0, float(np.linalg.norm(gradient))))


def project(
    constraints: Sequence[Constraint], quotes: Mapping[str, QuotedProbability]
) -> dict[str, float] | None:
    """The coherent probabilities of one component's markets; None if the solver failed."""
    markets = sorted({market for constraint in constraints for market in constraint.market_ids})
    index = {market: position for position, market in enumerate(markets)}
    a, b = _matrix(constraints, index)
    quoted = [quotes.get(market) for market in markets]
    p = np.array([quote.probability if quote else 0.5 for quote in quoted])
    w = np.array([quote.weight if quote else 0.0 for quote in quoted])  # free if unquoted
    has_quote = w > 0

    if np.all(a @ p <= b + FEASIBILITY_TOLERANCE):
        return dict(zip(markets, p.tolist(), strict=True))  # already coherent: nothing moves

    def objective(q: np.ndarray) -> float:
        kl = q * (np.log(q) - np.log(p)) + (1 - q) * (np.log1p(-q) - np.log1p(-p))
        return float(np.sum(w * kl))

    def gradient(q: np.ndarray) -> np.ndarray:
        return np.where(has_quote, w * (_logit(q) - _logit(p)), 0.0)

    result = minimize(
        objective,
        p,
        jac=gradient,
        method="SLSQP",
        bounds=Bounds(EDGE, 1 - EDGE),
        constraints=[{"type": "ineq", "fun": lambda q: b - a @ q, "jac": lambda q: -a}],
        options={"maxiter": SOLVER_ITERATIONS, "ftol": 1e-12},
    )
    q = np.clip(result.x, EDGE, 1 - EDGE)
    worst = float(np.max(a @ q - b))
    # SLSQP sometimes stops a hair from the optimum with "positive directional derivative",
    # a precision quirk. Its answer is accepted only if it provably is optimal (see below).
    if worst > FEASIBILITY_TOLERANCE or not (result.success or is_optimal(q, gradient(q), a, b)):
        logger.warning(
            "Coherence solve failed on %d markets (%s; worst violation %.2e)",
            len(markets),
            result.message,
            worst,
        )
        return None
    return dict(zip(markets, q.tolist(), strict=True))


def coherent_prices(
    constraints: Sequence[Constraint], quotes: Mapping[str, QuotedProbability]
) -> CoherenceResult:
    """Fair prices for every quoted market in a constrained component, component by component."""
    prices: list[FairPrice] = []
    components: list[ComponentResult] = []
    for component in connected_components(constraints):
        markets = sorted({market for c in component for market in c.market_ids})
        quoted = [market for market in markets if market in quotes]
        if not quoted:
            continue
        component_id = _component_id(markets)
        fair = project(component, quotes)
        incoherence = 0.0
        if fair is not None:
            for market in quoted:
                quote = quotes[market]
                incoherence += quote.weight * binary_kl(fair[market], quote.probability)
                prices.append(
                    FairPrice(market, quote.probability, fair[market], quote.weight, component_id)
                )
        components.append(
            ComponentResult(
                component_id, tuple(markets), len(component), incoherence, fair is not None
            )
        )
    return CoherenceResult(prices, components)
