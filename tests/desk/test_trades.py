from datetime import UTC, datetime, timedelta
from fractions import Fraction

import pytest
from hypothesis import given
from hypothesis import strategies as st

from marlowe.checks.pairs import PairCheck, check_pair
from marlowe.desk.trades import (
    Detection,
    PaperTrade,
    TradeStatus,
    enter_trade,
    guaranteed_return,
    settle_trade,
)
from marlowe.links.link import Link, LinkSource, Relation
from marlowe.market_data import Market, PriceLevel, Snapshot, Venue
from marlowe.money import Micros, MicroShares, parse_dollars, parse_shares
from marlowe.store.violations import Ledger
from tests.factories import make_market

DETECTED = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)
ENTRY = DETECTED + timedelta(minutes=5)
TITLE = make_market(id="kalshi:TITLE", fee_rate=Fraction(0), close_ts=ENTRY + timedelta(days=73))
FINAL = make_market(
    id="polymarket:FINAL",
    venue=Venue.POLYMARKET,
    fee_rate=Fraction(0),
    close_ts=ENTRY + timedelta(days=36),
)
MARKETS = {market.id: market for market in (TITLE, FINAL)}
LINK = Link(
    "kalshi:TITLE",
    "polymarket:FINAL",
    Relation.IMPLIES,
    LinkSource.HUMAN,
    1.0,
    "",
    True,
    TITLE.rules_hash,
    FINAL.rules_hash,
)
DETECTION = Detection(Ledger.LABELED, LINK.id, DETECTED)
NO_BUFFER = Micros(0)
ANY_SIZE = MicroShares(0)


def _snapshot(market: Market, yes: str, no: str, size: str = "100") -> Snapshot:
    shares = parse_shares(size)
    return Snapshot(
        market.id,
        ENTRY,
        None,
        PriceLevel(parse_dollars(yes), shares),
        None,
        PriceLevel(parse_dollars(no), shares),
        None,
    )


def _bundle(title_no: str, final_yes: str) -> PairCheck | None:
    return check_pair(
        LINK, TITLE, FINAL, _snapshot(TITLE, "0.30", title_no), _snapshot(FINAL, final_yes, "0.80")
    )


def _open_trade() -> PaperTrade:
    # Title implies final: buy final Yes (25c) and title No (70c) for 95c, $1 guaranteed.
    bundle = _bundle(title_no="0.70", final_yes="0.25")
    return enter_trade(
        DETECTION,
        ENTRY,
        bundle,
        MARKETS,
        buffer=NO_BUFFER,
        min_size=ANY_SIZE,
    )


def test_entry_uses_the_bundle_and_locks_until_the_last_leg_resolves() -> None:
    trade = _open_trade()
    assert trade.status is TradeStatus.OPEN
    assert (trade.cost, trade.fees, trade.guaranteed_payout) == (95_000_000, 0, 100_000_000)
    assert trade.guaranteed_profit == 5_000_000
    assert trade.resolve_by_ts == TITLE.close_ts
    assert trade.id == f"{LINK.id}@20261223T120000"


def test_a_chance_gone_by_the_next_scan_is_recorded_not_entered() -> None:
    assert (
        enter_trade(DETECTION, ENTRY, None, MARKETS, buffer=NO_BUFFER, min_size=ANY_SIZE).status
        is TradeStatus.GONE
    )
    thin = _bundle(title_no="0.70", final_yes="0.295")  # 0.5c left: under a 1c buffer
    trade = enter_trade(
        DETECTION,
        ENTRY,
        thin,
        MARKETS,
        buffer=parse_dollars("0.01"),
        min_size=ANY_SIZE,
    )
    assert trade.status is TradeStatus.GONE
    assert guaranteed_return(trade) is None


# The outcomes "title implies final" allows: (title, final) never (yes, no).
ALLOWED = [("yes", "yes"), ("no", "yes"), ("no", "no")]


@pytest.mark.parametrize(("title", "final"), ALLOWED)
def test_every_outcome_the_link_allows_pays_the_guarantee(title: str, final: str) -> None:
    settled = settle_trade(_open_trade(), {TITLE.id: title, FINAL.id: final}, ENTRY)
    assert settled.status is TradeStatus.SETTLED
    assert settled.settled_payout is not None
    assert settled.settled_payout >= settled.guaranteed_payout


def test_an_outcome_the_link_ruled_out_breaks_the_trade() -> None:
    settled = settle_trade(_open_trade(), {TITLE.id: "yes", FINAL.id: "no"}, ENTRY)
    assert settled.status is TradeStatus.BROKEN
    assert settled.settled_payout == 0


def test_waits_until_every_leg_has_resolved() -> None:
    trade = _open_trade()
    assert settle_trade(trade, {FINAL.id: "yes"}, ENTRY) is trade


def test_return_is_per_year_of_locked_capital() -> None:
    returns = guaranteed_return(_open_trade())
    assert returns is not None
    assert returns.lock_days == pytest.approx(73)
    assert returns.total_return == pytest.approx(5 / 95)
    assert returns.annualized_return == pytest.approx(5 / 95 * 365 / 73)


@given(title_no=st.integers(1, 99), final_yes=st.integers(1, 99), outcome=st.sampled_from(ALLOWED))
def test_any_entered_bundle_pays_its_guarantee_when_the_link_holds(
    title_no: int, final_yes: int, outcome: tuple[str, str]
) -> None:
    bundle = _bundle(title_no=f"0.{title_no:02d}", final_yes=f"0.{final_yes:02d}")
    trade = enter_trade(
        DETECTION, ENTRY, bundle, MARKETS, buffer=Micros(-(10**9)), min_size=ANY_SIZE
    )
    settled = settle_trade(trade, {TITLE.id: outcome[0], FINAL.id: outcome[1]}, ENTRY)
    assert settled.status is TradeStatus.SETTLED
