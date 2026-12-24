"""Small builders for graph tests: links, groups and quoted ranges by market name."""

from marlowe.graph.prices import QuotedRange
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


def ranges(**quotes: tuple[float, float]) -> dict[str, QuotedRange]:
    """Quoted (bid, ask) ranges by market name."""
    return {market: QuotedRange(market, bid, ask) for market, (bid, ask) in quotes.items()}


def points(**probabilities: float) -> dict[str, QuotedRange]:
    """Quotes with no spread: each market names one probability."""
    return ranges(**{market: (p, p) for market, p in probabilities.items()})
