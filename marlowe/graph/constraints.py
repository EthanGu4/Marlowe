"""Links and groups as linear constraints on the markets' probabilities.

Every link says something linear about the probabilities q of the markets' Yes outcomes:

* A implies B: q_A <= q_B, written q_A - q_B <= 0.
* A excludes B: they cannot both be Yes, so q_A + q_B <= 1.
* An exclusive group (at most one Yes): q_1 + ... + q_n <= 1.
* Equivalent markets arrive as two implies links, A -> B and B -> A, which force q_A = q_B.

Writing all of them as ``sum(coefficient * q) <= bound`` lets one solver handle every kind.
Nothing here assumes some market must win: an exclusive group is "at most one", never
"exactly one", for the same reason the group check keeps its "none" outcome.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from itertools import combinations

from marlowe.links.groups import LinkGroup
from marlowe.links.link import Link, Relation


@dataclass(frozen=True)
class Constraint:
    """``sum(coefficient * q[market] for market, coefficient in terms) <= bound``."""

    terms: tuple[tuple[str, int], ...]
    bound: int
    source: str  # the link or group id, so a fair price can be traced to what moved it

    @property
    def market_ids(self) -> tuple[str, ...]:
        return tuple(market for market, _ in self.terms)


def link_constraint(link: Link) -> Constraint:
    """The inequality one link imposes."""
    if link.relation is Relation.IMPLIES:
        return Constraint(((link.market_a, 1), (link.market_b, -1)), 0, link.id)
    return Constraint(((link.market_a, 1), (link.market_b, 1)), 1, link.id)


def group_constraint(group: LinkGroup) -> Constraint:
    """At most one market of an exclusive group resolves Yes."""
    return Constraint(tuple((market, 1) for market in group.market_ids), 1, group.id)


def graph_constraints(links: Iterable[Link], groups: Iterable[LinkGroup]) -> list[Constraint]:
    """Every verified link and group as a constraint, without duplicates.

    An excludes link between two markets of the same exclusive group adds nothing the group's
    sum does not already say (q_A + q_B <= 1 follows from the sum of all n being <= 1), and an
    event of 88 nominees would otherwise bring 3,828 of them, so those are dropped.
    """
    verified_groups = [group for group in groups if group.verified]
    covered = {
        frozenset(pair) for group in verified_groups for pair in combinations(group.market_ids, 2)
    }
    constraints = [group_constraint(group) for group in verified_groups]
    seen: set[tuple[tuple[tuple[str, int], ...], int]] = set()
    for link in links:
        if not link.verified:
            continue
        if (
            link.relation is Relation.EXCLUDES
            and frozenset((link.market_a, link.market_b)) in covered
        ):
            continue
        constraint = link_constraint(link)
        key = (constraint.terms, constraint.bound)
        if key not in seen:
            seen.add(key)
            constraints.append(constraint)
    return constraints
