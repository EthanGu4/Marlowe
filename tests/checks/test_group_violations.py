from dataclasses import replace

from hypothesis import given, settings
from hypothesis import strategies as st

from marlowe.checks.group_violations import (
    CheckableGroups,
    find_group_violations,
    possibly_mispriced,
)
from marlowe.checks.lp_groups import check_group
from marlowe.market_data import PriceLevel, Snapshot
from marlowe.money import Micros, MicroShares, parse_dollars
from marlowe.store.parquet import snapshot_frame
from tests.checks.test_lp_groups import TS, _group, _markets, _snapshot


def test_three_cheap_nos_are_found_and_priced() -> None:
    markets = _markets(3)
    group = _group(markets)
    checkable = CheckableGroups.build([group], {m.id: m for m in markets})
    frame = snapshot_frame([_snapshot(m, yes="0.40", no="0.66") for m in markets])
    [check] = find_group_violations(checkable, frame)
    assert check.group_id == group.id
    assert check.gross_edge_per_share == parse_dollars("0.01")


def test_consistent_groups_are_skipped_before_the_solver() -> None:
    markets = _markets(3)
    checkable = CheckableGroups.build([_group(markets)], {m.id: m for m in markets})
    frame = snapshot_frame([_snapshot(m, yes="0.34", no="0.67") for m in markets])
    assert possibly_mispriced(checkable, frame) == []


def test_a_group_whose_rules_changed_is_not_checked() -> None:
    markets = _markets(3)
    group = _group(markets)
    changed = {m.id: m for m in markets} | {markets[0].id: replace(markets[0], rules_text="New")}
    assert CheckableGroups.build([group], changed).groups == {}


prices = st.one_of(st.none(), st.integers(min_value=1_000, max_value=999_000))


@settings(max_examples=200, deadline=None)
@given(
    st.integers(min_value=3, max_value=6).flatmap(
        lambda n: st.lists(st.tuples(prices, prices), min_size=n, max_size=n)
    )
)
def test_the_pre_check_never_skips_a_group_the_solver_would_flag(
    quotes: list[tuple[int | None, int | None]],
) -> None:
    markets = _markets(len(quotes))
    group = _group(markets)
    size = MicroShares(10_000_000)
    snapshots = [
        Snapshot(
            market.id,
            TS,
            None,
            None if yes is None else PriceLevel(Micros(yes), size),
            None,
            None if no is None else PriceLevel(Micros(no), size),
            None,
        )
        for market, (yes, no) in zip(markets, quotes, strict=True)
    ]
    by_id = {market.id: market for market in markets}
    solved = check_group(group, by_id, {s.market_id: s for s in snapshots})
    shortlisted = possibly_mispriced(
        CheckableGroups.build([group], by_id), snapshot_frame(snapshots)
    )
    if solved is not None:
        assert shortlisted == [group.id]
