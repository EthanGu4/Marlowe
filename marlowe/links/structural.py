"""Structural links: rules read straight off how a venue organises its markets.

Two kinds, both within a single venue event:

* **Threshold ladders.** Kalshi lists "50,000+ yards", "60,000+ yards" and so on as separate
  markets with numeric strikes. Clearing the higher bar means clearing the lower one, so the
  higher rung *implies* the lower rung. Only rungs on the same underlying compare: one
  receiving-yards event holds a ladder per player, and "Bryant 60+" says nothing about
  "Cook 40+".
* **Exclusive events.** When the venue guarantees at most one market in an event resolves Yes
  (one Pope, one nominee), every pair of markets in it *excludes* each other.

Each link is then checked against the two markets' written terms (``verify.py``).
"""

from collections import defaultdict
from collections.abc import Iterable, Iterator, Mapping
from itertools import combinations

from marlowe.links.link import Link, LinkSource, Relation
from marlowe.links.verify import MarketTerms, compare_terms
from marlowe.market_data import Market, Strike, StrikeType

_LOWER_BOUNDED = {StrikeType.GREATER, StrikeType.GREATER_OR_EQUAL}
_UPPER_BOUNDED = {StrikeType.LESS, StrikeType.LESS_OR_EQUAL}


def _by_event(markets: Iterable[Market]) -> dict[tuple[str, str], list[Market]]:
    groups: dict[tuple[str, str], list[Market]] = defaultdict(list)
    for market in markets:
        groups[(market.venue, market.event_id)].append(market)
    return groups


def _by_ladder(markets: Iterable[Market]) -> dict[tuple[str, str, str], list[Market]]:
    """Numeric markets grouped by venue, event and underlying: one group per real ladder."""
    groups: dict[tuple[str, str, str], list[Market]] = defaultdict(list)
    for market in markets:
        if market.strike is not None:
            groups[(market.venue, market.event_id, market.underlying)].append(market)
    return groups


def strike_implies(a: Strike, b: Strike) -> bool:
    """True if every value that makes ``a`` Yes also makes ``b`` Yes, and the two differ.

    For lower bounds, "value > 60,000" implies "value > 50,000": a higher floor is the
    stronger condition. A strict bound at the same number (">") implies an inclusive one
    (">="), but not the reverse. Upper bounds mirror this. Identical strikes are not links.
    """
    if a.type in _LOWER_BOUNDED and b.type in _LOWER_BOUNDED:
        if a.floor is None or b.floor is None:
            return False
        if a.floor != b.floor:
            return a.floor > b.floor
        return a.type is StrikeType.GREATER and b.type is StrikeType.GREATER_OR_EQUAL
    if a.type in _UPPER_BOUNDED and b.type in _UPPER_BOUNDED:
        if a.cap is None or b.cap is None:
            return False
        if a.cap != b.cap:
            return a.cap < b.cap
        return a.type is StrikeType.LESS and b.type is StrikeType.LESS_OR_EQUAL
    return False


def _structural_link(
    stronger: Market, weaker: Market, relation: Relation, terms: Mapping[str, MarketTerms]
) -> Link:
    rules = compare_terms(terms[stronger.id], terms[weaker.id])
    return Link(
        market_a=stronger.id,
        market_b=weaker.id,
        relation=relation,
        source=LinkSource.STRUCTURAL,
        confidence=1.0,
        evidence=rules.evidence,
        verified=rules.agree,
        rules_hash_a=stronger.rules_hash,
        rules_hash_b=weaker.rules_hash,
    )


def _terms_by_id(markets: Iterable[Market], *, allow_names: bool) -> dict[str, MarketTerms]:
    return {market.id: MarketTerms.of(market, allow_names=allow_names) for market in markets}


def find_ladder_links(markets: Iterable[Market]) -> Iterator[Link]:
    """``implies`` links between every pair of rungs in each numeric ladder event.

    Every pair, not just neighbours: a rung with a wide spread can hide a mispricing between
    the rungs either side of it.
    """
    for ladder in _by_ladder(markets).values():
        # Ladder rungs may differ only in their numbers.
        terms = _terms_by_id(ladder, allow_names=False)
        rungs = [(market, market.strike) for market in ladder if market.strike]
        for (a, strike_a), (b, strike_b) in combinations(rungs, 2):
            if strike_implies(strike_a, strike_b):
                yield _structural_link(a, b, Relation.IMPLIES, terms)
            elif strike_implies(strike_b, strike_a):
                yield _structural_link(b, a, Relation.IMPLIES, terms)


def find_exclusive_links(markets: Iterable[Market]) -> Iterator[Link]:
    """``excludes`` links between every pair of markets in each exclusive event."""
    for event_markets in _by_event(markets).values():
        members = sorted(
            (market for market in event_markets if market.exclusive_event),
            key=lambda market: market.id,
        )
        # Candidates in one exclusive event may also differ in their names.
        terms = _terms_by_id(members, allow_names=True)
        for a, b in combinations(members, 2):
            yield _structural_link(a, b, Relation.EXCLUDES, terms)


def find_structural_links(markets: Iterable[Market]) -> list[Link]:
    """All structural links among ``markets``."""
    market_list = list(markets)
    return [*find_ladder_links(market_list), *find_exclusive_links(market_list)]
