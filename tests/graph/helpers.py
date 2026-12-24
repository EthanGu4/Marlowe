"""Small builders for graph tests: links, groups and quotes by market name."""

from marlowe.graph.prices import QuotedProbability
from marlowe.links.groups import GroupKind, LinkGroup, exclusive_outcomes
from marlowe.links.link import Link, LinkSource, Relation


def implies(a: str, b: str, *, verified: bool = True) -> Link:
    return Link(a, b, Relation.IMPLIES, LinkSource.HUMAN, 1.0, "", verified, "ha", "hb")


def excludes(a: str, b: str) -> Link:
    a, b = sorted((a, b))
    return Link(a, b, Relation.EXCLUDES, LinkSource.STRUCTURAL, 1.0, "", True, "ha", "hb")


def exclusive_group(*markets: str) -> LinkGroup:
    return LinkGroup(
        "kalshi",
        "EVENT",
        GroupKind.EXCLUSIVE,
        markets,
        tuple("h" for _ in markets),
        exclusive_outcomes(len(markets)),
        "",
        True,
    )


def quote(market: str, probability: float, weight: float = 1.0) -> QuotedProbability:
    return QuotedProbability(market, probability, weight)


def quotes(**probabilities: float) -> dict[str, QuotedProbability]:
    return {market: quote(market, p) for market, p in probabilities.items()}
