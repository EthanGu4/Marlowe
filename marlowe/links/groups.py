"""Link groups: three or more markets tied together by one rule, checked as a whole.

A pair check sees two markets at a time, and some mispricings only show across a group. In an
event where at most one market can resolve Yes, take three markets whose No asks are 66c each.
Every pair costs $1.32 for a guaranteed $1, so no pair is mispriced. But all three Nos cost
$1.98 and pay at least $2, because at most one of the three can be Yes. The group check
(``checks/lp_groups.py``) finds such bundles with a linear program over the group's outcomes.

A group lists its markets and its **outcome matrix**: one row per way the group can resolve,
saying which markets are Yes in it. An exclusive event of n markets has n + 1 rows: "market i
alone is Yes" for each i, plus "none is Yes". Marlowe never assumes one of them must win (a
venue may settle every market No, or list an "Other" outcome it does not trade), so the "none"
row is always kept. Extra rows only make the check stricter, never looser.
"""

import hashlib
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum

from marlowe.links.verify import MarketTerms
from marlowe.market_data import Market

MIN_GROUP_SIZE = 3  # two markets are a pair, which the pair check already covers


class GroupKind(StrEnum):
    EXCLUSIVE = "exclusive"  # at most one market in the group resolves Yes


@dataclass(frozen=True)
class LinkGroup:
    """Markets whose joint outcomes are limited to the rows of ``outcomes``.

    ``outcomes[s][j]`` is True when market ``market_ids[j]`` resolves Yes in outcome ``s``.
    Only verified groups may reach the paper desk, as with links.
    """

    venue: str
    event_id: str
    kind: GroupKind
    market_ids: tuple[str, ...]
    rules_hashes: tuple[str, ...]  # the rules versions the evidence was judged against
    outcomes: tuple[tuple[bool, ...], ...]
    evidence: str
    verified: bool

    @property
    def id(self) -> str:
        """Stable key for the kind and exact membership; a new member makes a new group."""
        key = f"{self.kind}|{'|'.join(sorted(self.market_ids))}"
        return hashlib.sha256(key.encode("utf-8")).hexdigest()[:24]


def exclusive_outcomes(size: int) -> tuple[tuple[bool, ...], ...]:
    """Outcome rows for ``size`` markets of which at most one is Yes: each alone, then none."""
    alone = tuple(tuple(column == row for column in range(size)) for row in range(size))
    return (*alone, (False,) * size)


def _agreeing_members(members: list[Market]) -> tuple[list[Market], str]:
    """The members whose terms match the event's common template, and why others were left out.

    Same test as for exclusive pairs (``verify.py``), applied to the whole group at once:
    every member's question and rules must reduce to the same skeleton once its own name is
    removed, and no two members may be word-for-word identical (then nothing written says
    which outcome each one is). A member that breaks the template is dropped, not trusted.
    """
    terms = {market.id: MarketTerms.of(market, allow_names=True) for market in members}
    skeletons = Counter(terms[market.id].skeleton for market in members)
    common, _ = skeletons.most_common(1)[0]
    word_counts = Counter(terms[market.id].words for market in members)
    agreeing = [
        market
        for market in members
        if terms[market.id].skeleton == common and word_counts[terms[market.id].words] == 1
    ]
    dropped = len(members) - len(agreeing)
    evidence = f"{len(agreeing)} of {len(members)} markets match the event's rules template"
    if dropped:
        evidence += f"; {dropped} differ beyond their names or duplicate another, so are left out"
    return agreeing, evidence


def _exclusive_group(members: list[Market]) -> LinkGroup:
    agreeing, evidence = _agreeing_members(members)
    verified = len(agreeing) >= MIN_GROUP_SIZE
    # Too few agree to check: keep every member so a reviewer sees the whole event.
    chosen = agreeing if verified else members
    return LinkGroup(
        venue=chosen[0].venue,
        event_id=chosen[0].event_id,
        kind=GroupKind.EXCLUSIVE,
        market_ids=tuple(market.id for market in chosen),
        rules_hashes=tuple(market.rules_hash for market in chosen),
        outcomes=exclusive_outcomes(len(chosen)),
        evidence=evidence,
        verified=verified,
    )


def find_exclusive_groups(markets: Iterable[Market]) -> list[LinkGroup]:
    """One group per exclusive event with at least ``MIN_GROUP_SIZE`` markets."""
    events: dict[tuple[str, str], list[Market]] = defaultdict(list)
    for market in markets:
        if market.exclusive_event:
            events[(market.venue, market.event_id)].append(market)
    return [
        _exclusive_group(sorted(members, key=lambda market: market.id))
        for members in events.values()
        if len(members) >= MIN_GROUP_SIZE
    ]
