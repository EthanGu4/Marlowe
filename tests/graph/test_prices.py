from datetime import UTC, datetime

import pytest

from marlowe.graph.prices import EDGE, quoted_range
from marlowe.market_data import PriceLevel, Snapshot
from marlowe.money import parse_dollars, parse_shares

SEEN = datetime(2026, 12, 24, tzinfo=UTC)


def _snapshot(bid: str | None, ask: str | None) -> Snapshot:
    def level(price: str | None) -> PriceLevel | None:
        return PriceLevel(parse_dollars(price), parse_shares("10")) if price else None

    return Snapshot("kalshi:M", SEEN, level(bid), level(ask), None, None, None)


def test_a_quote_is_the_range_from_bid_to_ask() -> None:
    quote = quoted_range(_snapshot("0.40", "0.45"))
    assert quote is not None
    assert (quote.bid, quote.ask) == (pytest.approx(0.40), pytest.approx(0.45))
    assert quote.midpoint == pytest.approx(0.425)


def test_a_missing_side_leaves_the_range_open() -> None:
    longshot = quoted_range(_snapshot(None, "0.05"))  # "at most 5%", nothing more
    assert longshot is not None
    assert (longshot.bid, longshot.ask) == (EDGE, pytest.approx(0.05))
    favourite = quoted_range(_snapshot("0.90", None))
    assert favourite is not None
    assert favourite.ask == 1 - EDGE


def test_an_empty_book_says_nothing() -> None:
    assert quoted_range(_snapshot(None, None)) is None
