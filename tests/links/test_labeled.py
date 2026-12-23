from datetime import UTC, datetime

import pytest

from marlowe.links.labeled import links_fingerprint, links_from_label
from marlowe.links.link import LinkSource, Relation
from marlowe.links.pair_relation import PairRelation
from marlowe.store.labels import Label

TS = datetime(2026, 12, 23, 20, 0, tzinfo=UTC)


def _label(relation: PairRelation) -> Label:
    return Label("kalshi:K", "polymarket:P", "hash-k", "hash-p", relation, "human", TS)


def test_a_implies_b_is_one_link_from_a() -> None:
    (link,) = links_from_label(_label(PairRelation.A_IMPLIES_B))
    assert (link.market_a, link.market_b, link.relation) == (
        "kalshi:K",
        "polymarket:P",
        Relation.IMPLIES,
    )
    assert (link.rules_hash_a, link.rules_hash_b) == ("hash-k", "hash-p")
    assert link.source is LinkSource.HUMAN
    assert link.verified


def test_b_implies_a_turns_the_pair_and_its_rules_round() -> None:
    (link,) = links_from_label(_label(PairRelation.B_IMPLIES_A))
    assert (link.market_a, link.market_b) == ("polymarket:P", "kalshi:K")
    assert (link.rules_hash_a, link.rules_hash_b) == ("hash-p", "hash-k")


def test_equivalence_is_both_directions() -> None:
    links = links_from_label(_label(PairRelation.EQUIVALENT))
    assert {(link.market_a, link.relation) for link in links} == {
        ("kalshi:K", Relation.IMPLIES),
        ("polymarket:P", Relation.IMPLIES),
    }


def test_excludes_keeps_the_stored_order() -> None:
    (link,) = links_from_label(_label(PairRelation.EXCLUDES))
    assert (link.market_a, link.relation) == ("kalshi:K", Relation.EXCLUDES)


@pytest.mark.parametrize("relation", [PairRelation.NONE, PairRelation.UNSURE])
def test_no_link_and_unsure_claim_nothing(relation: PairRelation) -> None:
    assert links_from_label(_label(relation)) == []


def test_fingerprint_follows_links_and_rules_not_order() -> None:
    links = links_from_label(_label(PairRelation.EQUIVALENT))
    assert links_fingerprint(links) == links_fingerprint(list(reversed(links)))
    changed = links_from_label(
        Label("kalshi:K", "polymarket:P", "new", "hash-p", PairRelation.EQUIVALENT, "human", TS)
    )
    assert links_fingerprint(changed) != links_fingerprint(links)
