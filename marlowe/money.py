"""Exact money and quantity units.

Both venues quote below one cent (Polymarket ticks of $0.001, Kalshi steps of $0.0001) and size
orders in fractional contracts, so integer cents cannot hold their prices exactly. Marlowe stores
every dollar amount as integer **micro-dollars** (1e-6 USD) and every contract count as integer
**micro-shares** (1e-6 contracts). Both venues publish at most six decimals, so parsing is exact
and all pricing math stays in integers. See docs/decisions.md.
"""

from decimal import Decimal, InvalidOperation
from typing import NewType

Micros = NewType("Micros", int)
"""A dollar amount in millionths of a dollar: $0.25 is Micros(250_000)."""

MicroShares = NewType("MicroShares", int)
"""A contract or share count in millionths: 12.5 contracts is MicroShares(12_500_000)."""

SCALE = 1_000_000
ONE_DOLLAR = Micros(SCALE)
ONE_CENT = Micros(SCALE // 100)


def _parse_scaled(text: str | float) -> int:
    """Parse a decimal string into an integer count of millionths, refusing to round.

    Floats are accepted because some venue fields arrive as JSON numbers; they go through
    ``repr`` so 0.1 parses as the decimal 0.1 rather than its binary approximation.
    """
    try:
        value = Decimal(text if isinstance(text, str) else repr(text))
    except InvalidOperation as error:
        raise ValueError(f"not a decimal number: {text!r}") from error
    scaled = value * SCALE
    if scaled != scaled.to_integral_value():
        raise ValueError(f"{text!r} has more than six decimal places")
    return int(scaled)


def parse_dollars(text: str | float) -> Micros:
    """Parse a dollar amount such as ``"0.5600"`` into micro-dollars."""
    return Micros(_parse_scaled(text))


def parse_shares(text: str | float) -> MicroShares:
    """Parse a contract count such as ``"13.00"`` into micro-shares."""
    return MicroShares(_parse_scaled(text))


def cost_of_shares(price: Micros, shares: MicroShares) -> Micros:
    """What ``shares`` cost at ``price``, rounded up when it falls between two micro-dollars.

    Rounding up keeps every simulated purchase at least as expensive as the real one.
    """
    return Micros(-(-price * shares // SCALE))


def format_dollars(amount: Micros) -> str:
    """Render micro-dollars as a dollar string for logs and reports, e.g. ``$0.373``."""
    return f"${Decimal(amount) / SCALE:.6f}".rstrip("0").rstrip(".")
