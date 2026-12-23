from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from marlowe.money import (
    ONE_DOLLAR,
    Micros,
    MicroShares,
    cost_of_shares,
    format_dollars,
    parse_dollars,
    parse_shares,
)


@pytest.mark.parametrize(
    ("text", "expected"),
    [("0.5600", 560_000), ("0.001", 1_000), ("1", 1_000_000), ("0.000001", 1), ("0", 0)],
)
def test_parse_dollars_is_exact(text: str, expected: int) -> None:
    assert parse_dollars(text) == expected


def test_parse_accepts_json_floats_without_binary_error() -> None:
    assert parse_dollars(0.1) == 100_000
    assert parse_dollars(0.002) == 2_000


def test_parse_shares_handles_fractional_contracts() -> None:
    assert parse_shares("2151131.59") == 2_151_131_590_000


def test_parse_refuses_to_round() -> None:
    with pytest.raises(ValueError, match="six decimal places"):
        parse_dollars("0.0000001")


def test_parse_rejects_garbage() -> None:
    with pytest.raises(ValueError, match="not a decimal"):
        parse_dollars("abc")


def test_format_dollars() -> None:
    assert format_dollars(parse_dollars("0.3730")) == "$0.373"
    assert format_dollars(ONE_DOLLAR) == "$1"


@given(st.integers(min_value=0, max_value=10**12))
def test_parse_round_trips_any_six_decimal_amount(micros: int) -> None:
    text = str(Decimal(micros) / 1_000_000)
    assert parse_dollars(text) == micros


def test_cost_of_shares_rounds_up_to_the_next_micro_dollar() -> None:
    assert cost_of_shares(Micros(333_333), MicroShares(3_000_000)) == 999_999
    assert cost_of_shares(Micros(1), MicroShares(1)) == 1  # 1e-12 dollars still costs a micro
    assert cost_of_shares(Micros(500_000), MicroShares(0)) == 0
