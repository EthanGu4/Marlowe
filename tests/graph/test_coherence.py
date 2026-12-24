import math

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from marlowe.graph.coherence import binary_kl, coherent_prices, connected_components
from marlowe.graph.constraints import graph_constraints
from tests.graph.helpers import excludes, exclusive_group, implies, points, ranges


def _sigmoid(x: float) -> float:
    return 1 / (1 + math.exp(-x))


def _logit(p: float) -> float:
    return math.log(p / (1 - p))


def _fair(links: list, quotes: dict, groups: list | None = None) -> dict[str, float]:
    result = coherent_prices(graph_constraints(links, groups or []), quotes)
    assert result.solved
    return {price.market_id: price.fair for price in result.prices}


def _incoherence(links: list, quotes: dict, groups: list | None = None) -> float:
    result = coherent_prices(graph_constraints(links, groups or []), quotes)
    return sum(component.incoherence for component in result.components)


def test_quotes_that_already_fit_are_left_alone() -> None:
    fair = _fair([implies("TITLE", "FINAL")], points(TITLE=0.25, FINAL=0.30))
    assert fair == {"FINAL": pytest.approx(0.30, abs=1e-5), "TITLE": pytest.approx(0.25, abs=1e-5)}
    assert _incoherence([implies("TITLE", "FINAL")], points(TITLE=0.25, FINAL=0.30)) == 0


def test_point_quotes_breaking_a_link_meet_at_the_average_log_odds() -> None:
    # Title 30% but final 25% breaks title -> final. With no spreads, both quotes cost the
    # same to move, so the optimum solves 2 logit(q) = logit(0.30) + logit(0.25).
    fair = _fair([implies("TITLE", "FINAL")], points(TITLE=0.30, FINAL=0.25))
    expected = _sigmoid((_logit(0.30) + _logit(0.25)) / 2)
    assert fair["TITLE"] == pytest.approx(expected, abs=1e-4)
    assert fair["FINAL"] == pytest.approx(expected, abs=1e-4)


def test_overlapping_ranges_cost_nothing() -> None:
    # The midpoints break the link (31.5% > 25%), but 28%-30% fits inside both ranges.
    quotes = ranges(TITLE=(0.28, 0.35), FINAL=(0.20, 0.30))
    fair = _fair([implies("TITLE", "FINAL")], quotes)
    assert fair["TITLE"] <= fair["FINAL"] + 1e-6
    assert 0.28 - 1e-5 <= fair["TITLE"] <= 0.35 + 1e-5
    assert _incoherence([implies("TITLE", "FINAL")], quotes) == pytest.approx(0, abs=1e-8)


def test_a_favourite_keeps_its_price_when_longshot_ranges_absorb_the_excess() -> None:
    # Midpoints sum to 116%, but the longshots' bids leave room: only they move.
    quotes = ranges(FAV=(0.54, 0.55), X=(0.01, 0.40), Y=(0.01, 0.40), Z=(0.01, 0.40))
    fair = _fair([], quotes, [exclusive_group("FAV", "X", "Y", "Z")])
    assert sum(fair.values()) <= 1 + 1e-6
    assert 0.54 - 1e-4 <= fair["FAV"] <= 0.55 + 1e-4


def test_an_unquoted_market_passes_the_constraint_through() -> None:
    # A -> B -> C with B unquoted acts like A -> C: B is free to sit between them.
    fair = _fair([implies("A", "B"), implies("B", "C")], points(A=0.30, C=0.25))
    assert fair["A"] == pytest.approx(fair["C"], abs=1e-4)
    assert "B" not in fair  # no quote, so no fair price is reported for it


def test_reports_shift_outside_and_components() -> None:
    result = coherent_prices(
        graph_constraints([implies("TITLE", "FINAL"), implies("P", "Q")], []),
        points(TITLE=0.30, FINAL=0.25, P=0.1, Q=0.2),
    )
    by_market = {price.market_id: price for price in result.prices}
    assert by_market["TITLE"].shift < 0 < by_market["FINAL"].shift
    assert by_market["TITLE"].outside > 0
    assert by_market["P"].outside == pytest.approx(0, abs=1e-5)
    assert len(result.components) == 2


def test_unconnected_markets_form_separate_components() -> None:
    constraints = graph_constraints([implies("A", "B"), implies("C", "D")], [])
    assert len(connected_components(constraints)) == 2


bound = st.floats(min_value=0.02, max_value=0.98)


@settings(max_examples=40, deadline=None)
@given(a=st.tuples(bound, bound), b=st.tuples(bound, bound))
def test_incoherence_appears_exactly_when_the_quotes_hold_an_arbitrage(
    a: tuple[float, float], b: tuple[float, float]
) -> None:
    # A implies B. Buying B Yes at its ask and A No at 1 - A's bid pays $1 in every outcome
    # the link allows, so it is an arbitrage (before fees) exactly when bid_A > ask_B. That
    # is also exactly when no coherent pair fits inside both ranges.
    quotes = ranges(A=tuple(sorted(a)), B=tuple(sorted(b)))
    arbitrage = quotes["A"].bid > quotes["B"].ask + 1e-3
    no_arbitrage = quotes["A"].bid < quotes["B"].ask - 1e-3
    incoherence = _incoherence([implies("A", "B")], quotes)
    if arbitrage:
        assert incoherence > 1e-7
    if no_arbitrage:
        assert incoherence == pytest.approx(0, abs=1e-7)


@settings(max_examples=40, deadline=None)
@given(quotes=st.lists(st.tuples(bound, bound), min_size=4, max_size=4))
def test_fair_prices_obey_every_link(quotes: list[tuple[float, float]]) -> None:
    named = ranges(**{name: tuple(sorted(q)) for name, q in zip("ABCD", quotes, strict=True)})
    fair = _fair([implies("A", "B"), implies("B", "C"), excludes("C", "D")], named)
    assert fair["A"] <= fair["B"] + 1e-6
    assert fair["B"] <= fair["C"] + 1e-6
    assert fair["C"] + fair["D"] <= 1 + 1e-6


def test_kl_is_zero_only_at_the_quote() -> None:
    assert binary_kl(0.3, 0.3) == 0
    assert binary_kl(0.31, 0.3) > 0
