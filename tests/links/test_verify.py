from dataclasses import replace

from marlowe.links.verify import check_template_rules
from marlowe.market_data import Market
from tests.factories import make_market, make_rung


def test_ladder_rungs_differing_only_in_strike_agree() -> None:
    check = check_template_rules(make_rung(60_000), make_rung(50_000), allow_names=False)
    assert check.agree
    assert "60" in check.evidence
    assert "50" in check.evidence


def test_candidates_differing_only_in_name_agree() -> None:
    a = make_market(
        question="Pope: Pietro Parolin",
        outcome_label="Pietro Parolin",
        rules_text="If Pietro Parolin becomes Pope before 2070, Yes.",
    )
    b = make_market(
        question="Pope: Luis Tagle",
        outcome_label="Luis Tagle",
        rules_text="If Luis Tagle becomes Pope before 2070, Yes.",
    )
    assert check_template_rules(a, b, allow_names=True).agree


def test_shared_description_with_names_in_question_agrees() -> None:
    # Polymarket negRisk markets share one description; the name lives in the question.
    rules = "Resolves Yes if the named individual wins the 2028 nomination."
    a = make_market(
        question="Will Gavin Newsom win?", outcome_label="Gavin Newsom", rules_text=rules
    )
    b = make_market(
        question="Will Pete Buttigieg win?", outcome_label="Pete Buttigieg", rules_text=rules
    )
    assert check_template_rules(a, b, allow_names=True).agree


def test_extra_difference_in_rules_is_not_explained_by_labels() -> None:
    low = make_rung(50_000)
    high = replace(make_rung(60_000), rules_text=make_rung(60_000).rules_text + " Playoffs count.")
    check = check_template_rules(high, low, allow_names=False)
    assert not check.agree
    assert "playoffs" in check.evidence


def test_a_different_year_is_not_waved_through_as_a_number() -> None:
    a = make_market(question="Q", outcome_label="A", rules_text="If A wins in 2027, Yes.")
    b = make_market(question="Q", outcome_label="B", rules_text="If B wins in 2028, Yes.")
    check = check_template_rules(a, b, allow_names=True)
    assert not check.agree
    assert "2027" in check.evidence


def test_identical_terms_cannot_verify_anything() -> None:
    market = make_market()
    other = replace(market, id="kalshi:OTHER")
    assert not check_template_rules(market, other, allow_names=True).agree


def _receiving(player: str, yards: int) -> Market:
    label = f"{player}: {yards}+"
    return make_market(
        id=f"kalshi:RECYDS-{player}-{yards}",
        question=f"Buffalo vs Denver: Receiving Yards: {label}",
        rules_text=f"If {player} records {yards}+ receiving yards in the Buffalo vs Denver game, "
        "then the market resolves to Yes.",
        outcome_label=label,
    )


def test_ladder_rungs_of_different_players_do_not_agree() -> None:
    # Regression: a live check once "verified" Bryant 60+ implies Cook 40+.
    check = check_template_rules(
        _receiving("Pat Bryant", 60), _receiving("James Cook III", 40), allow_names=False
    )
    assert not check.agree
    assert "bryant" in check.evidence


def test_same_player_rungs_still_agree() -> None:
    check = check_template_rules(
        _receiving("Pat Bryant", 60), _receiving("Pat Bryant", 40), allow_names=False
    )
    assert check.agree
