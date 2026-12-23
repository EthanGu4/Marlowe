from datetime import UTC, datetime
from fractions import Fraction

from hypothesis import given, settings
from hypothesis import strategies as st

from marlowe.checks.lp_groups import GroupCheck, check_group
from marlowe.checks.pairs import Outcome
from marlowe.links.groups import GroupKind, LinkGroup, exclusive_outcomes
from marlowe.market_data import Market, PriceLevel, Snapshot
from marlowe.money import SCALE, Micros, MicroShares, parse_dollars, parse_shares
from tests.factories import make_market

TS = datetime(2026, 12, 23, tzinfo=UTC)
FEE_FREE = Fraction(0)


def _markets(count: int, fee_rate: Fraction = FEE_FREE) -> list[Market]:
    return [make_market(id=f"kalshi:E-{i}", fee_rate=fee_rate) for i in range(count)]


def _group(markets: list[Market]) -> LinkGroup:
    return LinkGroup(
        venue="kalshi",
        event_id="E",
        kind=GroupKind.EXCLUSIVE,
        market_ids=tuple(market.id for market in markets),
        rules_hashes=tuple(market.rules_hash for market in markets),
        outcomes=exclusive_outcomes(len(markets)),
        evidence="test",
        verified=True,
    )


def _level(price: Micros | None, size: MicroShares) -> PriceLevel | None:
    return None if price is None else PriceLevel(price, size)


def _snapshot(market: Market, yes: str | None, no: str | None, size: str = "100") -> Snapshot:
    shares = parse_shares(size)
    return Snapshot(
        market.id,
        TS,
        None,
        _level(parse_dollars(yes) if yes else None, shares),
        None,
        _level(parse_dollars(no) if no else None, shares),
        None,
    )


def _check(markets: list[Market], snapshots: list[Snapshot]) -> GroupCheck | None:
    return check_group(
        _group(markets),
        {market.id: market for market in markets},
        {snapshot.market_id: snapshot for snapshot in snapshots},
    )


def test_three_nos_that_no_pair_can_see() -> None:
    # Each pair of Nos costs $1.32 for a guaranteed $1: no pair is mispriced. All three cost
    # $1.98 and pay at least $2, because at most one market is Yes: 99c per $1 of payout.
    markets = _markets(3)
    check = _check(markets, [_snapshot(m, yes="0.40", no="0.66") for m in markets])
    assert check is not None
    assert check.gross_edge_per_share == parse_dollars("0.01")
    assert [(leg.outcome, leg.shares) for leg in check.legs] == [
        (Outcome.NO, parse_shares("100"))
    ] * 3
    assert check.guaranteed_payout == parse_dollars("200")
    assert check.net_edge == parse_dollars("2")  # $200 payout - $198 cost, no fees
    assert check.net_edge_per_share == parse_dollars("0.01")


def test_four_nos_need_a_third_of_a_share_each() -> None:
    # Four Nos at 70c pay at least 3 of 4: $2.80 for $3, so 93.3c per $1. Any three cost
    # $2.10 for $2 (105c per $1), so the solver has to use all four.
    markets = _markets(4)
    check = _check(markets, [_snapshot(m, yes="0.35", no="0.70") for m in markets])
    assert check is not None
    assert check.gross_edge_per_share == 66_666  # $1 - $2.80 / 3, rounded down
    assert len(check.legs) == 4


def test_bundle_is_limited_by_the_thinnest_leg() -> None:
    markets = _markets(3)
    sizes = ["100", "50", "100"]
    snapshots = [
        _snapshot(m, yes="0.40", no="0.66", size=s) for m, s in zip(markets, sizes, strict=True)
    ]
    check = _check(markets, snapshots)
    assert check is not None
    assert {leg.shares for leg in check.legs} == {parse_shares("50")}
    assert check.guaranteed_payout == parse_dollars("100")


def test_kalshi_fees_turn_a_one_cent_gap_into_a_loss() -> None:
    markets = _markets(3, fee_rate=Fraction(1))
    check = _check(markets, [_snapshot(m, yes="0.40", no="0.66") for m in markets])
    assert check is not None
    assert check.gross_edge_per_share == parse_dollars("0.01")
    # Each leg: 0.07 * 100 * 0.66 * 0.34 = $1.5708 in fees.
    assert check.total_fees == 3 * parse_dollars("1.5708")
    assert check.net_edge == parse_dollars("2") - 3 * parse_dollars("1.5708")
    assert not check.is_flagged(buffer=parse_dollars("0.01"), min_size=parse_shares("1"))


def test_fair_prices_are_not_a_violation() -> None:
    markets = _markets(3)
    check = _check(markets, [_snapshot(m, yes="0.34", no="0.67") for m in markets])
    assert check is None  # Nos cost $2.01 for at least $2


def test_yes_asks_alone_cannot_cover_the_none_outcome() -> None:
    # Buying every Yes pays nothing if no market wins, so it is never a guaranteed bundle.
    markets = _markets(3)
    assert _check(markets, [_snapshot(m, yes="0.10", no=None) for m in markets]) is None


def _payout_in(check: GroupCheck, markets: list[Market], outcome: tuple[bool, ...]) -> int:
    yes = {market.id: won for market, won in zip(markets, outcome, strict=True)}
    return sum(
        leg.shares for leg in check.legs if yes[leg.market_id] == (leg.outcome is Outcome.YES)
    )


prices = st.integers(min_value=1_000, max_value=999_000)
sizes = st.integers(min_value=1, max_value=500_000_000)


@settings(max_examples=200, deadline=None)
@given(
    st.integers(min_value=3, max_value=6).flatmap(
        lambda n: st.lists(
            st.tuples(st.one_of(st.none(), prices), st.one_of(st.none(), prices), sizes),
            min_size=n,
            max_size=n,
        )
    ),
    st.sampled_from([FEE_FREE, Fraction(1)]),
)
def test_every_bundle_pays_its_guarantee_in_every_outcome(
    quotes: list[tuple[int | None, int | None, int]], fee_rate: Fraction
) -> None:
    markets = _markets(len(quotes), fee_rate)
    snapshots = [
        Snapshot(
            market.id,
            TS,
            None,
            _level(None if yes is None else Micros(yes), MicroShares(size)),
            None,
            _level(None if no is None else Micros(no), MicroShares(size)),
            None,
        )
        for market, (yes, no, size) in zip(markets, quotes, strict=True)
    ]
    check = _check(markets, snapshots)
    if check is None:
        return
    for outcome in exclusive_outcomes(len(markets)):
        assert _payout_in(check, markets, outcome) >= check.guaranteed_payout
    assert all(0 < leg.shares <= leg.available for leg in check.legs)
    assert check.net_edge == check.guaranteed_payout - check.total_cost - check.total_fees
    if check.is_flagged(buffer=Micros(0), min_size=MicroShares(1)):
        for outcome in exclusive_outcomes(len(markets)):
            payout = _payout_in(check, markets, outcome)
            assert payout - check.total_cost - check.total_fees > 0


@settings(max_examples=200, deadline=None)
@given(
    st.lists(st.integers(min_value=0, max_value=100), min_size=4, max_size=7),
    st.lists(st.integers(min_value=0, max_value=50_000), min_size=14, max_size=14),
)
def test_prices_from_any_probability_are_never_a_violation(
    weights: list[int], markups: list[int]
) -> None:
    # Draw probabilities for "market i wins" and "none wins"; price every Yes at or above its
    # probability and every No at or above one minus it. No bundle can then beat $1.
    if sum(weights) == 0:
        return
    total = sum(weights)
    *market_weights, _none = weights
    markets = _markets(len(market_weights))
    snapshots = []
    for i, (market, weight) in enumerate(zip(markets, market_weights, strict=True)):
        p = Fraction(weight, total)
        yes = min(SCALE, -(-p * SCALE // 1) + markups[2 * i])
        no = min(SCALE, -(-(1 - p) * SCALE // 1) + markups[2 * i + 1])
        size = MicroShares(SCALE * 10)
        snapshots.append(
            Snapshot(
                market.id,
                TS,
                None,
                PriceLevel(Micros(int(yes)), size),
                None,
                PriceLevel(Micros(int(no)), size),
                None,
            )
        )
    assert _check(markets, snapshots) is None
