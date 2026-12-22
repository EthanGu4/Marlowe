"""Taker fees for every venue, computed exactly and rounded the way each venue rounds.

Marlowe only simulates buying at the ask, so only taker fees matter. All amounts are integer
micro-dollars (see ``marlowe/money.py``). Each venue's rules carry the source and the date they
were checked; re-check them before trusting a result that depends on fees.

Both venues use the same fee curve, ``coefficient * contracts * p * (1 - p)``. It is largest at
p = 0.50 and falls to zero at 0 and 1, so fees eat most of the edge in mid-priced markets.
"""

from dataclasses import dataclass
from fractions import Fraction

from marlowe.market_data import Market, Venue
from marlowe.money import SCALE, Micros, MicroShares

# Kalshi -----------------------------------------------------------------------------------
# Taker fee = 0.07 * C * P * (1 - P) * series fee_multiplier.
# Rounding: "Fee from the fee model, rounded up to the nearest $0.000001" (verified 2026-12-21,
#   https://docs.kalshi.com/getting_started/fee_rounding.md).
# UNVERIFIED: the 0.07 coefficient. It comes from the project guide; the official schedule
#   (https://kalshi.com/fee-schedule) could not be fetched on 2026-12-21. Check it by hand.
# Series carry fee_type and fee_multiplier (GET /series); on 2026-12-21, 18,260 of 18,275
#   series had multiplier 1, 14 had 0 and 1 had 0.5.
KALSHI_TAKER_COEFFICIENT = Fraction(7, 100)

# Polymarket -------------------------------------------------------------------------------
# fee = C * feeRate * p * (1 - p), taker only; makers pay nothing.
# "Fees are rounded to 5 decimal places. The smallest fee charged is 0.00001 USDC."
# Verified 2026-12-21, https://docs.polymarket.com/trading/fees.md. The rate comes from each
# market's Gamma `feeSchedule`. The docs do not say which way the rounding goes, so Marlowe
# rounds up: it can overstate a fee by under $0.00001 but never understate one.
POLYMARKET_FEE_STEP = Micros(10)  # 0.00001 USDC


@dataclass(frozen=True)
class PolymarketFeeSchedule:
    """A market's fee terms, from the Gamma ``feesEnabled`` and ``feeSchedule`` fields."""

    enabled: bool
    rate: Fraction
    exponent: int = 1


def _ceil_to_step(amount: Fraction, step: int) -> Micros:
    """Round a micro-dollar amount up to the next multiple of ``step`` micro-dollars."""
    steps = -(-amount // step)  # ceiling division, exact for Fractions
    return Micros(int(steps) * step)


def _quadratic_fee(price: Micros, shares: MicroShares, coefficient: Fraction) -> Fraction:
    """Exact fee in micro-dollars for ``coefficient * C * p * (1 - p)``.

    With p = price / SCALE and C = shares / SCALE, the fee in micro-dollars is
    coefficient * shares * price * (SCALE - price) / SCALE**2.
    """
    if not 0 <= price <= SCALE:
        raise ValueError(f"price must be between $0 and $1, got {price} micro-dollars")
    if shares < 0:
        raise ValueError(f"shares must be non-negative, got {shares}")
    return coefficient * shares * price * (SCALE - price) / SCALE**2


def kalshi_taker_fee(
    price: Micros, shares: MicroShares, fee_multiplier: Fraction = Fraction(1)
) -> Micros:
    """Kalshi taker fee for buying ``shares`` contracts at ``price``, rounded up to $0.000001."""
    exact = _quadratic_fee(price, shares, KALSHI_TAKER_COEFFICIENT * fee_multiplier)
    return _ceil_to_step(exact, step=1)


def polymarket_taker_fee(
    price: Micros, shares: MicroShares, schedule: PolymarketFeeSchedule
) -> Micros:
    """Polymarket taker fee for buying ``shares`` at ``price``, rounded up to $0.00001."""
    if not schedule.enabled:
        return Micros(0)
    if schedule.exponent != 1:
        # The docs only give the p * (1 - p) curve; refuse to guess at other exponents.
        raise ValueError(f"unverified Polymarket fee exponent {schedule.exponent}")
    exact = _quadratic_fee(price, shares, schedule.rate)
    return _ceil_to_step(exact, step=POLYMARKET_FEE_STEP)


def taker_fee(market: Market, price: Micros, shares: MicroShares) -> Micros:
    """The taker fee for buying ``shares`` of either outcome of ``market`` at ``price``.

    The fee curve is symmetric in p and 1 - p, so the same call prices Yes and No legs.
    """
    match market.venue:
        case Venue.KALSHI:
            return kalshi_taker_fee(price, shares, market.fee_rate)
        case Venue.POLYMARKET:
            schedule = PolymarketFeeSchedule(enabled=market.fee_rate > 0, rate=market.fee_rate)
            return polymarket_taker_fee(price, shares, schedule)
