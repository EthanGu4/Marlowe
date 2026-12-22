from datetime import UTC, datetime
from fractions import Fraction
from itertools import product

import pytest
from hypothesis import given
from hypothesis import strategies as st

from marlowe.checks.pairs import Outcome, PairCheck, bundle_outcomes, check_pair
from marlowe.links.link import Link, LinkSource, Relation
from marlowe.market_data import Market, PriceLevel, Snapshot
from marlowe.money import SCALE, Micros, MicroShares, parse_dollars, parse_shares
from tests.factories import make_market

TS = datetime(2026, 12, 21, tzinfo=UTC)
FEE_FREE = Fraction(0)


def _link(relation: Relation, a: Market, b: Market) -> Link:
    return Link(a.id, b.id, relation, LinkSource.STRUCTURAL, 1.0, "test", True, "h", "h")


def _snapshot(
    market: Market, yes_ask: str | None, no_ask: str | None, size: str = "100"
) -> Snapshot:
    def level(price: str | None) -> PriceLevel | None:
        return None if price is None else PriceLevel(parse_dollars(price), parse_shares(size))

    return Snapshot(market.id, TS, None, level(yes_ask), None, level(no_ask), None)


TITLE = make_market(id="kalshi:TITLE", fee_rate=FEE_FREE)
FINAL = make_market(id="kalshi:FINAL", fee_rate=FEE_FREE)


def test_title_implies_final_example_from_the_project_guide() -> None:
    # Title Yes 30c (so title No 70c) and final Yes 25c: final Yes + title No costs 95c.
    check = check_pair(
        _link(Relation.IMPLIES, TITLE, FINAL),
        TITLE,
        FINAL,
        _snapshot(TITLE, yes_ask="0.30", no_ask="0.70"),
        _snapshot(FINAL, yes_ask="0.25", no_ask="0.75"),
    )
    assert check is not None
    assert [(leg.market_id, leg.outcome) for leg in check.legs] == [
        ("kalshi:TITLE", Outcome.NO),
        ("kalshi:FINAL", Outcome.YES),
    ]
    assert check.gross_edge_per_share == parse_dollars("0.05")
    assert check.net_edge == parse_dollars("5.00")  # 100 shares, no fees
    assert check.is_flagged(buffer=parse_dollars("0.01"), min_size=parse_shares("1"))


def test_kalshi_fees_on_both_legs_come_off_the_edge() -> None:
    title, final = make_market(id="kalshi:T"), make_market(id="kalshi:F")
    check = check_pair(
        _link(Relation.IMPLIES, title, final),
        title,
        final,
        _snapshot(title, "0.30", "0.70"),
        _snapshot(final, "0.25", "0.75"),
    )
    assert check is not None
    # 0.07 * 100 * 0.70 * 0.30 = 1.47 and 0.07 * 100 * 0.25 * 0.75 = 1.3125
    assert check.total_fees == parse_dollars("2.7825")
    assert check.net_edge == parse_dollars("2.2175")


def test_excludes_buys_both_nos() -> None:
    a, b = (
        make_market(id="kalshi:A", fee_rate=FEE_FREE),
        make_market(id="kalshi:B", fee_rate=FEE_FREE),
    )
    check = check_pair(
        _link(Relation.EXCLUDES, a, b), a, b, _snapshot(a, None, "0.45"), _snapshot(b, None, "0.50")
    )
    assert check is not None
    assert [leg.outcome for leg in check.legs] == [Outcome.NO, Outcome.NO]
    assert check.gross_edge_per_share == parse_dollars("0.05")


def test_bundle_is_limited_by_the_thinner_ask() -> None:
    check = check_pair(
        _link(Relation.IMPLIES, TITLE, FINAL),
        TITLE,
        FINAL,
        _snapshot(TITLE, "0.30", "0.70", size="12.5"),
        _snapshot(FINAL, "0.25", "0.75", size="100"),
    )
    assert check is not None
    assert check.size == parse_shares("12.5")
    assert not check.is_flagged(buffer=parse_dollars("0.01"), min_size=parse_shares("20"))


def test_missing_ask_means_no_bundle() -> None:
    link = _link(Relation.IMPLIES, TITLE, FINAL)
    assert (
        check_pair(
            link, TITLE, FINAL, _snapshot(TITLE, "0.3", None), _snapshot(FINAL, "0.25", "0.75")
        )
        is None
    )


def _possible_worlds(relation: Relation) -> list[tuple[bool, bool]]:
    """Every (A is Yes, B is Yes) combination the link allows."""
    worlds = list(product([True, False], repeat=2))
    if relation is Relation.IMPLIES:
        return [(a, b) for a, b in worlds if not a or b]
    return [(a, b) for a, b in worlds if not (a and b)]


@pytest.mark.parametrize("relation", list(Relation))
def test_bundle_pays_at_least_a_dollar_in_every_possible_world(relation: Relation) -> None:
    outcome_a, outcome_b = bundle_outcomes(relation)
    for a_yes, b_yes in _possible_worlds(relation):
        paid = (a_yes == (outcome_a is Outcome.YES)) + (b_yes == (outcome_b is Outcome.YES))
        assert paid >= 1, (relation, a_yes, b_yes)


prices = st.integers(min_value=1, max_value=SCALE - 1).map(Micros)
sizes = st.integers(min_value=1, max_value=10_000 * SCALE).map(MicroShares)


@given(st.sampled_from(list(Relation)), prices, prices, sizes, sizes)
def test_flagged_bundles_really_profit_in_every_world(
    relation: Relation, price_a: Micros, price_b: Micros, size_a: MicroShares, size_b: MicroShares
) -> None:
    a, b = make_market(id="kalshi:A"), make_market(id="polymarket:B", fee_rate=Fraction(5, 100))
    level_a, level_b = PriceLevel(price_a, size_a), PriceLevel(price_b, size_b)
    snapshot_a = Snapshot(a.id, TS, None, level_a, None, level_a, None)
    snapshot_b = Snapshot(b.id, TS, None, level_b, None, level_b, None)
    check = check_pair(_link(relation, a, b), a, b, snapshot_a, snapshot_b)
    assert isinstance(check, PairCheck)
    # Accounting: the edge is exactly payout minus everything paid out.
    assert check.net_edge == check.guaranteed_payout - check.total_cost - check.total_fees
    if check.is_flagged(buffer=Micros(10_000), min_size=MicroShares(1)):
        for a_yes, b_yes in _possible_worlds(relation):
            winners = sum(
                leg.outcome is (Outcome.YES if yes else Outcome.NO)
                for leg, yes in zip(check.legs, (a_yes, b_yes), strict=True)
            )
            payout = winners * check.size  # each winning share pays $1 = SCALE micros
            assert payout - check.total_cost - check.total_fees > 0


@given(st.sampled_from(list(Relation)), prices, prices, sizes)
def test_consistent_prices_are_never_flagged(
    relation: Relation, price_a: Micros, price_b: Micros, size: MicroShares
) -> None:
    if price_a + price_b < SCALE:
        return  # only consistent prices: the two legs cost at least $1
    a, b = (
        make_market(id="kalshi:A", fee_rate=FEE_FREE),
        make_market(id="kalshi:B", fee_rate=FEE_FREE),
    )
    level_a, level_b = PriceLevel(price_a, size), PriceLevel(price_b, size)
    check = check_pair(
        _link(relation, a, b),
        a,
        b,
        Snapshot(a.id, TS, None, level_a, None, level_a, None),
        Snapshot(b.id, TS, None, level_b, None, level_b, None),
    )
    assert check is not None
    assert check.net_edge <= 0
    assert not check.is_flagged(buffer=Micros(0), min_size=MicroShares(1))
