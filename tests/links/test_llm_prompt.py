import pytest
from pydantic import ValidationError

from marlowe.links.llm_prompt import (
    JUDGEMENT_SCHEMA,
    SYSTEM_PROMPT,
    LinkJudgement,
    evidence_holds,
    pair_prompt,
)
from marlowe.market_data import Venue
from tests.factories import make_market

TITLE = make_market(
    id="kalshi:TITLE",
    question="2027 Pro Basketball Champion: Los Angeles L",
    rules_text=(
        "If Los Angeles L wins the 2027 Pro Basketball Finals,\nthen the market resolves to Yes."
    ),
)
FINAL = make_market(
    id="polymarket:FINAL",
    venue=Venue.POLYMARKET,
    question="Will the Lakers reach the 2027 NBA Finals?",
    rules_text="Resolves Yes if the Los Angeles Lakers play in the 2027 NBA Finals.",
)


def _judgement(**overrides: object) -> LinkJudgement:
    fields: dict[str, object] = {
        "relation": "a_implies_b",
        "confidence": 0.9,
        "evidence_a": ["wins the 2027 Pro Basketball Finals, then"],
        "evidence_b": ["play in the 2027 NBA Finals"],
        "reasoning": "Winning the Finals requires playing in them.",
    }
    fields.update(overrides)
    return LinkJudgement.model_validate(fields)


def test_prompt_shows_both_markets_in_full_with_a_first() -> None:
    prompt = pair_prompt(TITLE, FINAL)
    assert prompt.index("Market A (kalshi") < prompt.index("Market B (polymarket")
    assert TITLE.rules_text in prompt
    assert FINAL.rules_text in prompt
    assert "closes 2027-06-30 00:00 UTC" in prompt


def test_schema_and_model_agree_on_the_relations() -> None:
    properties = JUDGEMENT_SCHEMA["properties"]
    assert isinstance(properties, dict)
    enum = properties["relation"]["enum"]
    for relation in enum:
        _judgement(relation=relation)
    assert set(JUDGEMENT_SCHEMA["required"]) == set(LinkJudgement.model_fields)  # type: ignore[arg-type]


def test_every_relation_is_explained_in_the_prompt() -> None:
    for relation in ("a_implies_b", "b_implies_a", "equivalent", "excludes", "none"):
        assert f"- {relation}:" in SYSTEM_PROMPT


def test_confidence_outside_zero_to_one_is_rejected() -> None:
    with pytest.raises(ValidationError):
        _judgement(confidence=1.2)


def test_verbatim_quotes_hold_across_line_breaks_and_case() -> None:
    # The rules wrap after "Finals,"; the quote crosses that line break and changes case.
    assert evidence_holds(
        _judgement(evidence_a=["WINS the 2027 pro basketball finals, then"]), TITLE, FINAL
    )


def test_an_invented_quote_fails() -> None:
    invented = _judgement(evidence_b=["the Lakers win the 2027 conference title"])
    assert not evidence_holds(invented, TITLE, FINAL)


def test_a_quote_must_come_from_its_own_market() -> None:
    swapped = _judgement(evidence_a=["play in the 2027 NBA Finals"])
    assert not evidence_holds(swapped, TITLE, FINAL)


def test_a_link_needs_quotes_from_both_markets() -> None:
    assert not evidence_holds(_judgement(evidence_b=[]), TITLE, FINAL)


def test_no_link_needs_no_quotes() -> None:
    assert evidence_holds(_judgement(relation="none", evidence_a=[], evidence_b=[]), TITLE, FINAL)
