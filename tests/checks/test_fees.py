from fractions import Fraction

import pytest
from hypothesis import given
from hypothesis import strategies as st

from marlowe.checks.fees import (
    PolymarketFeeSchedule,
    kalshi_taker_fee,
    polymarket_taker_fee,
    taker_fee,
)
from marlowe.market_data import Venue
from marlowe.money import SCALE, Micros, MicroShares, parse_dollars, parse_shares
from tests.factories import make_market

prices = st.integers(min_value=0, max_value=SCALE).map(Micros)
share_counts = st.integers(min_value=0, max_value=10**6 * SCALE).map(MicroShares)

SPORTS = PolymarketFeeSchedule(enabled=True, rate=Fraction(5, 100))
ECONOMICS = PolymarketFeeSchedule(enabled=True, rate=Fraction(1, 100))


@pytest.mark.parametrize(
    ("schedule", "price", "expected"),
    [
        # Worked examples for 100 shares, https://docs.polymarket.com/trading/fees.md (2026-12-21)
        (SPORTS, "0.50", "1.25"),
        (SPORTS, "0.10", "0.45"),
        (ECONOMICS, "0.50", "0.25"),
    ],
)
def test_polymarket_matches_documented_examples(
    schedule: PolymarketFeeSchedule, price: str, expected: str
) -> None:
    fee = polymarket_taker_fee(parse_dollars(price), parse_shares("100"), schedule)
    assert fee == parse_dollars(expected)


def test_polymarket_rounds_up_to_five_decimals() -> None:
    # 1 share at $0.99 with rate 0.01: exact fee $0.000099 rounds up to $0.0001.
    fee = polymarket_taker_fee(parse_dollars("0.99"), parse_shares("1"), ECONOMICS)
    assert fee == parse_dollars("0.0001")


def test_polymarket_fee_free_market() -> None:
    free = PolymarketFeeSchedule(enabled=False, rate=Fraction(0))
    assert polymarket_taker_fee(parse_dollars("0.5"), parse_shares("100"), free) == 0


def test_polymarket_refuses_unverified_exponent() -> None:
    odd = PolymarketFeeSchedule(enabled=True, rate=Fraction(5, 100), exponent=2)
    with pytest.raises(ValueError, match="exponent"):
        polymarket_taker_fee(parse_dollars("0.5"), parse_shares("1"), odd)


def test_kalshi_formula_at_fifty_cents() -> None:
    # 0.07 * 100 * 0.5 * 0.5 = $1.75. This checks the formula, not a venue-published example.
    assert kalshi_taker_fee(parse_dollars("0.50"), parse_shares("100")) == parse_dollars("1.75")


def test_kalshi_rounds_up_to_the_micro_dollar() -> None:
    # 0.07 * 1 * 0.003 * 0.997 = $0.00020937 rounds up to $0.000210.
    assert kalshi_taker_fee(parse_dollars("0.003"), parse_shares("1")) == parse_dollars("0.00021")


def test_kalshi_fee_multiplier_scales_fee() -> None:
    price, shares = parse_dollars("0.40"), parse_shares("10")
    assert kalshi_taker_fee(price, shares, Fraction(0)) == 0
    half = kalshi_taker_fee(price, shares, Fraction(1, 2))
    assert half * 2 == kalshi_taker_fee(price, shares)


@pytest.mark.parametrize("price", [-1, SCALE + 1])
def test_rejects_prices_outside_zero_to_one(price: int) -> None:
    with pytest.raises(ValueError, match="between"):
        kalshi_taker_fee(Micros(price), parse_shares("1"))


@given(prices, share_counts)
def test_kalshi_fee_never_understates_and_overstates_by_under_a_micro(
    price: Micros, shares: MicroShares
) -> None:
    exact = Fraction(7, 100) * shares * price * (SCALE - price) / SCALE**2
    fee = kalshi_taker_fee(price, shares)
    assert exact <= fee < exact + 1


@given(prices, share_counts)
def test_polymarket_fee_never_understates_and_overstates_by_under_a_step(
    price: Micros, shares: MicroShares
) -> None:
    exact = Fraction(5, 100) * shares * price * (SCALE - price) / SCALE**2
    fee = polymarket_taker_fee(price, shares, SPORTS)
    assert exact <= fee < exact + 10
    assert fee % 10 == 0


@given(prices, share_counts)
def test_fee_is_symmetric_around_fifty_cents(price: Micros, shares: MicroShares) -> None:
    mirrored = Micros(SCALE - price)
    assert kalshi_taker_fee(price, shares) == kalshi_taker_fee(mirrored, shares)


def test_taker_fee_dispatches_on_venue() -> None:
    price, shares = parse_dollars("0.50"), parse_shares("100")
    kalshi = make_market(venue=Venue.KALSHI, fee_rate=Fraction(1))
    polymarket = make_market(venue=Venue.POLYMARKET, fee_rate=Fraction(5, 100))
    fee_free = make_market(venue=Venue.POLYMARKET, fee_rate=Fraction(0))
    assert taker_fee(kalshi, price, shares) == parse_dollars("1.75")
    assert taker_fee(polymarket, price, shares) == parse_dollars("1.25")
    assert taker_fee(fee_free, price, shares) == 0
