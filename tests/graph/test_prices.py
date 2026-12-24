from datetime import UTC, datetime

import pytest

from marlowe.graph.prices import quoted_probability
from marlowe.market_data import PriceLevel, Snapshot
from marlowe.money import parse_dollars, parse_shares

UTC_NOW = datetime(2026, 12, 24, tzinfo=UTC)


def _snapshot(bid: str | None, ask: str | None) -> Snapshot:
    def level(price: str | None) -> PriceLevel | None:
        return PriceLevel(parse_dollars(price), parse_shares("10")) if price else None

    return Snapshot("kalshi:M", UTC_NOW, level(bid), level(ask), None, None, None)


def test_midpoint_weighted_by_the_spread() -> None:
    tight = quoted_probability(_snapshot("0.49", "0.51"))
    wide = quoted_probability(_snapshot("0.40", "0.60"))
    assert tight is not None
    assert wide is not None
    assert tight.probability == pytest.approx(0.50)
    assert tight.weight == pytest.approx(1 / 0.03)
    assert tight.weight / wide.weight == pytest.approx(0.21 / 0.03)


def test_needs_both_sides_of_the_yes_book() -> None:
    assert quoted_probability(_snapshot(None, "0.51")) is None
    assert quoted_probability(_snapshot("0.49", None)) is None
