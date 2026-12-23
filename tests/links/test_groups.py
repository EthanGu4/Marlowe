from dataclasses import replace

from marlowe.links.groups import (
    GroupKind,
    exclusive_outcomes,
    find_exclusive_groups,
)
from marlowe.market_data import Market
from tests.factories import make_market


def candidate(name: str, event_id: str = "E") -> Market:
    return make_market(
        id=f"kalshi:{event_id}-{name}",
        event_id=event_id,
        question=f"Winner: {name}",
        outcome_label=name,
        rules_text=f"If {name} wins the election, then the market resolves to Yes.",
        exclusive_event=True,
    )


def test_exclusive_outcomes_are_each_alone_then_none() -> None:
    assert exclusive_outcomes(3) == (
        (True, False, False),
        (False, True, False),
        (False, False, True),
        (False, False, False),
    )


def test_every_outcome_row_has_at_most_one_yes() -> None:
    assert all(sum(row) <= 1 for row in exclusive_outcomes(7))


def test_an_exclusive_event_of_three_becomes_one_verified_group() -> None:
    [group] = find_exclusive_groups([candidate(n) for n in ("Ann", "Bea", "Cid")])
    assert group.kind is GroupKind.EXCLUSIVE
    assert group.market_ids == ("kalshi:E-Ann", "kalshi:E-Bea", "kalshi:E-Cid")
    assert group.verified
    assert len(group.outcomes) == 4


def test_pairs_and_non_exclusive_events_make_no_group() -> None:
    pair = [candidate("Ann"), candidate("Bea")]
    plain = [replace(candidate(n, "P"), exclusive_event=False) for n in ("Ann", "Bea", "Cid")]
    assert find_exclusive_groups(pair + plain) == []


def test_groups_never_span_events() -> None:
    markets = [candidate("Ann", "E1"), candidate("Bea", "E1"), candidate("Cid", "E2")]
    assert find_exclusive_groups(markets) == []


def test_a_member_off_the_template_is_left_out() -> None:
    odd = replace(candidate("Dov"), rules_text="If Dov wins the primary, then Yes.")
    [group] = find_exclusive_groups([candidate(n) for n in ("Ann", "Bea", "Cid")] + [odd])
    assert "kalshi:E-Dov" not in group.market_ids
    assert group.verified
    assert "1 differ" in group.evidence


def test_identical_members_cannot_be_told_apart_and_are_left_out() -> None:
    twin = replace(candidate("Ann"), id="kalshi:E-Ann2")
    markets = [candidate(n) for n in ("Ann", "Bea", "Cid", "Dov")] + [twin]
    [group] = find_exclusive_groups(markets)
    assert group.market_ids == ("kalshi:E-Bea", "kalshi:E-Cid", "kalshi:E-Dov")
    assert group.verified


def test_too_few_agreeing_members_leaves_the_whole_group_for_review() -> None:
    twin = replace(candidate("Ann"), id="kalshi:E-Ann2")
    [group] = find_exclusive_groups([candidate(n) for n in ("Ann", "Bea", "Cid")] + [twin])
    assert not group.verified  # only two distinguishable members remain
    assert len(group.market_ids) == 4
    assert group.evidence.startswith("2 of 4")


def test_group_id_depends_on_membership_not_order() -> None:
    markets = [candidate(n) for n in ("Ann", "Bea", "Cid")]
    [forward] = find_exclusive_groups(markets)
    [backward] = find_exclusive_groups(list(reversed(markets)))
    [bigger] = find_exclusive_groups([*markets, candidate("Dov")])
    assert forward.id == backward.id != bigger.id
