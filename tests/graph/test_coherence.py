import math

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from marlowe.graph.coherence import (
    binary_kl,
    coherent_prices,
    connected_components,
    is_optimal,
    project,
)
from marlowe.graph.constraints import graph_constraints
from marlowe.graph.prices import QuotedProbability
from tests.graph.helpers import excludes, exclusive_group, implies, quote, quotes


def _sigmoid(x: float) -> float:
    return 1 / (1 + math.exp(-x))


def _logit(p: float) -> float:
    return math.log(p / (1 - p))


def test_prices_that_already_fit_are_left_alone() -> None:
    constraints = graph_constraints([implies("TITLE", "FINAL")], [])
    fair = project(constraints, quotes(TITLE=0.25, FINAL=0.30))
    assert fair == {"FINAL": 0.30, "TITLE": 0.25}


def test_a_broken_implication_meets_at_the_average_log_odds() -> None:
    # Title 30% but final 25% breaks title -> final. With equal weights, the stationary
    # condition 2 logit(q) = logit(0.30) + logit(0.25) gives the answer in closed form.
    fair = project(
        graph_constraints([implies("TITLE", "FINAL")], []), quotes(TITLE=0.30, FINAL=0.25)
    )
    assert fair is not None
    expected = _sigmoid((_logit(0.30) + _logit(0.25)) / 2)
    assert fair["TITLE"] == pytest.approx(expected, abs=1e-6)
    assert fair["FINAL"] == pytest.approx(expected, abs=1e-6)


def test_the_better_quoted_market_moves_less() -> None:
    # Weights 3 and 1: the meeting point is the 3:1 weighted average of the log-odds.
    priced = {"TITLE": quote("TITLE", 0.30, weight=3.0), "FINAL": quote("FINAL", 0.25)}
    fair = project(graph_constraints([implies("TITLE", "FINAL")], []), priced)
    assert fair is not None
    expected = _sigmoid((3 * _logit(0.30) + _logit(0.25)) / 4)
    assert fair["TITLE"] == pytest.approx(expected, abs=1e-6)


def test_overpriced_exclusive_markets_share_the_excess() -> None:
    fair = project(graph_constraints([excludes("A", "B")], []), quotes(A=0.6, B=0.6))
    assert fair is not None
    assert (fair["A"], fair["B"]) == (pytest.approx(0.5, abs=1e-6), pytest.approx(0.5, abs=1e-6))


def test_a_field_summing_past_one_is_scaled_back() -> None:
    group = exclusive_group("X", "Y", "Z")
    fair = project(graph_constraints([], [group]), quotes(X=0.4, Y=0.4, Z=0.4))
    assert fair is not None
    assert sum(fair.values()) == pytest.approx(1.0, abs=1e-6)
    assert fair["X"] == pytest.approx(1 / 3, abs=1e-5)


def test_an_unquoted_market_passes_the_constraint_through() -> None:
    # A -> B -> C with B unquoted acts like A -> C: B is free to sit between them.
    chain = graph_constraints([implies("A", "B"), implies("B", "C")], [])
    fair = project(chain, quotes(A=0.30, C=0.25))
    assert fair is not None
    assert fair["A"] == pytest.approx(fair["C"], abs=1e-6)
    assert fair["A"] <= fair["B"] + 1e-6 <= fair["C"] + 2e-6


def test_unconnected_markets_are_solved_separately() -> None:
    constraints = graph_constraints([implies("A", "B"), implies("C", "D")], [])
    assert len(connected_components(constraints)) == 2


def test_reports_incoherence_and_shift_per_market() -> None:
    result = coherent_prices(
        graph_constraints([implies("TITLE", "FINAL"), implies("P", "Q")], []),
        quotes(TITLE=0.30, FINAL=0.25, P=0.1, Q=0.2),
    )
    by_market = {price.market_id: price for price in result.prices}
    assert by_market["TITLE"].shift < 0 < by_market["FINAL"].shift
    assert by_market["P"].shift == 0
    incoherence = sorted(component.incoherence for component in result.components)
    assert incoherence[0] == 0 < incoherence[1]


probability = st.floats(min_value=0.01, max_value=0.99)


@settings(max_examples=60, deadline=None)
@given(
    prices=st.lists(probability, min_size=4, max_size=4),
    weights=st.lists(st.floats(min_value=0.5, max_value=50), min_size=4, max_size=4),
)
def test_fair_prices_obey_every_link_and_are_stable(
    prices: list[float], weights: list[float]
) -> None:
    names = ["A", "B", "C", "D"]
    links = [implies("A", "B"), implies("B", "C"), excludes("C", "D")]
    constraints = graph_constraints(links, [])
    priced = {
        name: QuotedProbability(name, p, w)
        for name, p, w in zip(names, prices, weights, strict=True)
    }
    fair = project(constraints, priced)
    assert fair is not None
    assert fair["A"] <= fair["B"] + 1e-6
    assert fair["B"] <= fair["C"] + 1e-6
    assert fair["C"] + fair["D"] <= 1 + 1e-6
    # Projecting coherent prices again moves nothing: the answer is a fixed point.
    again = project(constraints, {n: QuotedProbability(n, fair[n], 1.0) for n in names})
    assert again is not None
    assert all(again[n] == pytest.approx(fair[n], abs=1e-6) for n in names)


def test_kl_is_zero_only_at_the_quote() -> None:
    assert binary_kl(0.3, 0.3) == 0
    assert binary_kl(0.31, 0.3) > 0


def test_the_optimality_check_tells_the_optimum_from_a_merely_feasible_point() -> None:
    # Title -> final with title 30%, final 25%: both meet at the average log-odds m.
    a = np.array([[1.0, -1.0]])
    b = np.array([0.0])
    p = np.array([0.30, 0.25])

    def gradient(q: np.ndarray) -> np.ndarray:
        return np.log(q / (1 - q)) - np.log(p / (1 - p))

    m = _sigmoid((_logit(0.30) + _logit(0.25)) / 2)
    optimum = np.array([m, m])
    assert is_optimal(optimum, gradient(optimum), a, b)
    feasible_only = np.array([0.25, 0.25])  # obeys the link but moved only one market
    assert not is_optimal(feasible_only, gradient(feasible_only), a, b)
