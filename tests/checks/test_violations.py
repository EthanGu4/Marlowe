from dataclasses import replace
from datetime import UTC, datetime
from fractions import Fraction

from marlowe.checks.violations import CheckableLinks, find_violations
from marlowe.links.link import Link, LinkSource, Relation
from marlowe.market_data import Market, PriceLevel, Snapshot
from marlowe.money import parse_dollars, parse_shares
from marlowe.store.parquet import snapshot_frame
from tests.factories import make_market

TS = datetime(2026, 12, 21, tzinfo=UTC)
A = make_market(id="kalshi:A", fee_rate=Fraction(0))
B = make_market(id="kalshi:B", fee_rate=Fraction(0))


def _link(a: Market = A, b: Market = B) -> Link:
    return Link(
        a.id,
        b.id,
        Relation.EXCLUDES,
        LinkSource.STRUCTURAL,
        1.0,
        "",
        True,
        a.rules_hash,
        b.rules_hash,
    )


def _snapshot(market: Market, no_ask: str) -> Snapshot:
    level = PriceLevel(parse_dollars(no_ask), parse_shares("10"))
    return Snapshot(market.id, TS, None, None, None, level, None)


MARKETS = {A.id: A, B.id: B}


def _find(markets: dict[str, Market], snapshots: list[Snapshot]) -> list[object]:
    return list(
        find_violations(CheckableLinks.build([_link()], markets), snapshot_frame(snapshots))
    )


def test_reports_pairs_priced_below_a_dollar() -> None:
    [violation] = _find(MARKETS, [_snapshot(A, "0.45"), _snapshot(B, "0.50")])
    assert violation.gross_edge_per_share == parse_dollars("0.05")


def test_ignores_consistent_prices() -> None:
    assert _find(MARKETS, [_snapshot(A, "0.50"), _snapshot(B, "0.50")]) == []


def test_skips_links_whose_rules_changed_since_verification() -> None:
    changed = replace(A, rules_text="New rules.")
    assert _find({A.id: changed, B.id: B}, [_snapshot(A, "0.10"), _snapshot(B, "0.10")]) == []


def test_skips_markets_missing_from_the_scan() -> None:
    assert _find(MARKETS, [_snapshot(A, "0.10")]) == []


def test_vectorised_filter_agrees_with_the_exact_check_on_which_ask_to_use() -> None:
    # Implies buys A No and B Yes: a cheap A Yes must not create a false violation.
    implies = replace(_link(), relation=Relation.IMPLIES)
    cheap_wrong_side = Snapshot(
        A.id,
        TS,
        None,
        PriceLevel(parse_dollars("0.01"), parse_shares("10")),
        None,
        PriceLevel(parse_dollars("0.99"), parse_shares("10")),
        None,
    )
    b_yes = Snapshot(
        B.id, TS, None, PriceLevel(parse_dollars("0.50"), parse_shares("10")), None, None, None
    )
    checkable = CheckableLinks.build([implies], MARKETS)
    assert find_violations(checkable, snapshot_frame([cheap_wrong_side, b_yes])) == []
