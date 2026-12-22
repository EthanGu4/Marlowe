from dataclasses import replace

from marlowe.links.verify import check_template_rules
from tests.factories import make_market, make_rung


def test_ladder_rungs_differing_only_in_strike_agree() -> None:
    check = check_template_rules(make_rung(60_000), make_rung(50_000))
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
    assert check_template_rules(a, b).agree


def test_shared_description_with_names_in_question_agrees() -> None:
    # Polymarket negRisk markets share one description; the name lives in the question.
    rules = "Resolves Yes if the named individual wins the 2028 nomination."
    a = make_market(
        question="Will Gavin Newsom win?", outcome_label="Gavin Newsom", rules_text=rules
    )
    b = make_market(
        question="Will Pete Buttigieg win?", outcome_label="Pete Buttigieg", rules_text=rules
    )
    assert check_template_rules(a, b).agree


def test_extra_difference_in_rules_is_not_explained_by_labels() -> None:
    low = make_rung(50_000)
    high = replace(make_rung(60_000), rules_text=make_rung(60_000).rules_text + " Playoffs count.")
    check = check_template_rules(high, low)
    assert not check.agree
    assert "playoffs" in check.evidence


def test_a_different_year_is_not_waved_through_as_a_number() -> None:
    a = make_market(question="Q", outcome_label="A", rules_text="If A wins in 2027, Yes.")
    b = make_market(question="Q", outcome_label="B", rules_text="If B wins in 2028, Yes.")
    check = check_template_rules(a, b)
    assert not check.agree
    assert "2027" in check.evidence


def test_identical_terms_cannot_verify_anything() -> None:
    market = make_market()
    assert not check_template_rules(market, replace(market, id="kalshi:OTHER")).agree
