from dataclasses import replace

import pytest
from hypothesis import given
from hypothesis import strategies as st

from marlowe.links.link import Relation
from marlowe.links.structural import (
    find_exclusive_links,
    find_ladder_links,
    find_structural_links,
    strike_implies,
)
from marlowe.market_data import Strike, StrikeType
from tests.factories import make_market, make_rung

GREATER, AT_LEAST = StrikeType.GREATER, StrikeType.GREATER_OR_EQUAL
LESS, AT_MOST = StrikeType.LESS, StrikeType.LESS_OR_EQUAL


@pytest.mark.parametrize(
    ("a", "b", "expected"),
    [
        (Strike(GREATER, 60, None), Strike(GREATER, 50, None), True),
        (Strike(GREATER, 50, None), Strike(GREATER, 60, None), False),
        (Strike(GREATER, 50, None), Strike(AT_LEAST, 50, None), True),  # > 50 implies >= 50
        (Strike(AT_LEAST, 50, None), Strike(GREATER, 50, None), False),
        (Strike(GREATER, 50, None), Strike(GREATER, 50, None), False),  # identical: no link
        (Strike(LESS, 1, None), Strike(LESS, 2, None), False),  # cap missing
        (Strike(LESS, None, 1.0), Strike(LESS, None, 2.0), True),
        (Strike(AT_MOST, None, 2.0), Strike(LESS, None, 2.0), False),
        (Strike(GREATER, 1, None), Strike(LESS, None, 5.0), False),  # different directions
        (Strike(StrikeType.BETWEEN, 1, 2), Strike(StrikeType.BETWEEN, 0, 3), False),
    ],
)
def test_strike_implies(a: Strike, b: Strike, expected: bool) -> None:
    assert strike_implies(a, b) is expected


@given(
    st.sampled_from([GREATER, AT_LEAST]),
    st.sampled_from([GREATER, AT_LEAST]),
    st.integers(-100, 100),
    st.integers(-100, 100),
    st.integers(-200, 200),
)
def test_lower_bound_implication_holds_for_every_value(
    type_a: StrikeType, type_b: StrikeType, floor_a: int, floor_b: int, value: int
) -> None:
    a, b = Strike(type_a, floor_a, None), Strike(type_b, floor_b, None)

    def yes(strike: Strike, x: float) -> bool:
        assert strike.floor is not None
        return x > strike.floor if strike.type is GREATER else x >= strike.floor

    if strike_implies(a, b):
        for x in (value, floor_a, floor_b):
            assert not yes(a, x) or yes(b, x)


def test_ladder_links_every_pair_of_rungs_higher_to_lower() -> None:
    rungs = [make_rung(yards) for yards in (40_000, 50_000, 60_000)]
    links = list(find_ladder_links(rungs))
    pairs = {(link.market_a, link.market_b) for link in links}
    assert pairs == {
        ("kalshi:YDS-60000", "kalshi:YDS-50000"),
        ("kalshi:YDS-60000", "kalshi:YDS-40000"),
        ("kalshi:YDS-50000", "kalshi:YDS-40000"),
    }
    assert all(link.relation is Relation.IMPLIES and link.verified for link in links)


def test_ladders_never_cross_events() -> None:
    other_event = replace(make_rung(60_000), id="kalshi:OTHER-60000", event_id="OTHER")
    assert list(find_ladder_links([make_rung(50_000), other_event])) == []


def test_ladders_never_mix_underlyings_within_an_event() -> None:
    # One Kalshi receiving-yards event holds a ladder per player.
    bryant = [replace(make_rung(y), id=f"kalshi:B-{y}", underlying="bryant") for y in (40, 60)]
    cook = [replace(make_rung(y), id=f"kalshi:C-{y}", underlying="cook") for y in (20, 50)]
    pairs = {(link.market_a, link.market_b) for link in find_ladder_links(bryant + cook)}
    assert pairs == {("kalshi:B-60", "kalshi:B-40"), ("kalshi:C-50", "kalshi:C-20")}


def test_exclusive_event_links_every_pair_once() -> None:
    names = ["Ann", "Bea", "Cid"]
    markets = [
        make_market(
            id=f"kalshi:E-{name}",
            question=f"Winner: {name}",
            outcome_label=name,
            rules_text=f"If {name} wins, Yes.",
            exclusive_event=True,
        )
        for name in names
    ]
    links = list(find_exclusive_links(markets))
    assert len(links) == 3
    assert all(link.relation is Relation.EXCLUDES for link in links)
    assert all(link.market_a < link.market_b for link in links)
    assert all(link.verified for link in links)


def test_non_exclusive_events_get_no_exclusion_links() -> None:
    markets = [make_market(id="kalshi:A"), make_market(id="kalshi:B")]
    assert list(find_exclusive_links(markets)) == []


def test_find_structural_links_combines_both_kinds() -> None:
    ladder = [make_rung(50_000), make_rung(60_000)]
    exclusive = [
        make_market(
            id=f"kalshi:X-{n}",
            event_id="X",
            outcome_label=n,
            question=f"X: {n}",
            rules_text=f"If {n} wins, Yes.",
            exclusive_event=True,
        )
        for n in ("Ann", "Bea")
    ]
    relations = sorted(link.relation for link in find_structural_links(ladder + exclusive))
    assert relations == [Relation.EXCLUDES, Relation.IMPLIES]


def test_link_id_is_stable_and_direction_sensitive() -> None:
    [link] = find_ladder_links([make_rung(50_000), make_rung(60_000)])
    [again] = find_ladder_links([make_rung(60_000), make_rung(50_000)])
    assert link.id == again.id
    assert link.id != replace(link, market_a=link.market_b, market_b=link.market_a).id
