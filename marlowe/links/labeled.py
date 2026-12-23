"""Hand-labeled links: what a person's label of a pair means for the price checks.

A hand label is the strongest evidence Marlowe has that two markets are linked: a person read
both markets' full rules (CLAUDE.md, rule 6). Each label becomes links of the two kinds the
checks price. "A implies B" is one link, "B implies A" is that link turned round, equivalence
is both directions, and "excludes" is one unordered link. The label's rules hashes go with
them, so a rules change on either market drops the link from the checks until someone judges
the new rules.
"""

import hashlib
from collections.abc import Iterable

from marlowe.links.link import Link, LinkSource, Relation
from marlowe.links.pair_relation import PairRelation
from marlowe.store.labels import Label


def _link(label: Label, forward: bool, relation: Relation) -> Link:
    a, b = (label.market_a, label.market_b) if forward else (label.market_b, label.market_a)
    hash_a, hash_b = (
        (label.rules_hash_a, label.rules_hash_b)
        if forward
        else (label.rules_hash_b, label.rules_hash_a)
    )
    return Link(
        market_a=a,
        market_b=b,
        relation=relation,
        source=LinkSource.HUMAN,
        confidence=1.0,
        evidence=f"hand label '{label.relation}' by {label.labeler}, {label.labeled_ts:%Y-%m-%d}",
        verified=True,
        rules_hash_a=hash_a,
        rules_hash_b=hash_b,
    )


def links_from_label(label: Label) -> list[Link]:
    """The links one hand label claims; none for "no link" or "unsure"."""
    match label.relation:
        case PairRelation.A_IMPLIES_B:
            return [_link(label, True, Relation.IMPLIES)]
        case PairRelation.B_IMPLIES_A:
            return [_link(label, False, Relation.IMPLIES)]
        case PairRelation.EQUIVALENT:
            return [_link(label, True, Relation.IMPLIES), _link(label, False, Relation.IMPLIES)]
        case PairRelation.EXCLUDES:
            # Pairs are stored with market_a < market_b, as unordered links must be.
            return [_link(label, True, Relation.EXCLUDES)]
        case _:
            return []


def links_from_labels(labels: Iterable[Label]) -> list[Link]:
    return [link for label in labels for link in links_from_label(label)]


def links_fingerprint(links: Iterable[Link]) -> str:
    """Changes whenever a link is added, dropped, or judged against different rules."""
    parts = sorted(f"{link.id}|{link.rules_hash_a}|{link.rules_hash_b}" for link in links)
    return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()
