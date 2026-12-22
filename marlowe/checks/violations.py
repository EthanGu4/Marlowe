"""Run the pair check over every verified link in one scan.

A violation is any pair whose two asks cost less than $1 before fees. All of them are kept,
not only the tradable ones, because the study's funnel starts from every violation and then
asks how many survive fees, then size.
"""

from collections.abc import Iterable, Mapping

from marlowe.checks.pairs import PairCheck, check_pair, gross_edge_per_share
from marlowe.links.link import Link
from marlowe.market_data import Market, Snapshot


def _rules_unchanged(link: Link, market_a: Market, market_b: Market) -> bool:
    """A link counts only while both markets keep the rules it was verified against."""
    return market_a.rules_hash == link.rules_hash_a and market_b.rules_hash == link.rules_hash_b


def find_violations(
    links: Iterable[Link],
    markets: Mapping[str, Market],
    snapshots: Mapping[str, Snapshot],
) -> list[PairCheck]:
    """Every linked pair priced below $1 in this scan, fully checked with fees and size."""
    violations: list[PairCheck] = []
    for link in links:
        market_a, market_b = markets.get(link.market_a), markets.get(link.market_b)
        snapshot_a, snapshot_b = snapshots.get(link.market_a), snapshots.get(link.market_b)
        if market_a is None or market_b is None or snapshot_a is None or snapshot_b is None:
            continue
        if not _rules_unchanged(link, market_a, market_b):
            continue
        gross = gross_edge_per_share(link.relation, snapshot_a, snapshot_b)
        if gross is None or gross <= 0:
            continue
        check = check_pair(link, market_a, market_b, snapshot_a, snapshot_b)
        if check is not None:
            violations.append(check)
    return violations
