from dataclasses import replace
from datetime import UTC, datetime
from fractions import Fraction

from marlowe.checks.violations import find_violations
from marlowe.links.link import Link, LinkSource, Relation
from marlowe.market_data import Market, PriceLevel, Snapshot
from marlowe.money import parse_dollars, parse_shares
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


def test_reports_pairs_priced_below_a_dollar() -> None:
    snapshots = {A.id: _snapshot(A, "0.45"), B.id: _snapshot(B, "0.50")}
    [violation] = find_violations([_link()], MARKETS, snapshots)
    assert violation.gross_edge_per_share == parse_dollars("0.05")


def test_ignores_consistent_prices() -> None:
    snapshots = {A.id: _snapshot(A, "0.50"), B.id: _snapshot(B, "0.50")}
    assert find_violations([_link()], MARKETS, snapshots) == []


def test_skips_links_whose_rules_changed_since_verification() -> None:
    changed = replace(A, rules_text="New rules.")
    snapshots = {A.id: _snapshot(A, "0.10"), B.id: _snapshot(B, "0.10")}
    assert find_violations([_link()], {A.id: changed, B.id: B}, snapshots) == []


def test_skips_markets_missing_from_the_scan() -> None:
    assert find_violations([_link()], MARKETS, {A.id: _snapshot(A, "0.10")}) == []
