"""What the LLM is asked about a candidate pair, and how its answer is checked.

The model reads both markets' questions and full resolution rules and returns one relation
(named from market A's side), a confidence, short verbatim quotes from each market's text as
evidence, and a sentence of reasoning. The response format is enforced by structured outputs;
on top of that, every quote is checked against the markets' own text, because a link is only
real if the rules say so (CLAUDE.md, rule 6).

Bump ``PROMPT_VERSION`` whenever the prompt or schema changes: cached judgements are keyed by
it, so old answers are never mixed with new ones.
"""

import re
from typing import Literal

from pydantic import BaseModel, Field

from marlowe.market_data import Market

PROMPT_VERSION = "v1"

SYSTEM_PROMPT = """\
You compare two prediction markets and decide whether their resolution rules make one
market's outcome constrain the other's. Traders will rely on your answer to price the pair as
an arbitrage, so a wrong link loses money and a missed link only loses an opportunity.

Read both questions and the full rules of each market. Decide from the rules, not from the
titles: titles are often shorthand, and the rules say what actually counts.

Answer with exactly one relation, always named from market A's side:
- a_implies_b: in every possible outcome where A resolves Yes, B resolves Yes too.
- b_implies_a: in every possible outcome where B resolves Yes, A resolves Yes too.
- equivalent: A and B always resolve the same way (each implies the other).
- excludes: A and B can never both resolve Yes.
- none: neither outcome constrains the other, or you cannot rule out a case that breaks it.

A relation must hold in every case the rules allow, including the awkward ones. Before you
answer, look for a case that breaks it. Check:
- the event, person, team, office and place are the same, not merely similar;
- dates and deadlines: what happens before, on or after each market's window;
- thresholds and units, and whether each boundary is inclusive;
- the source of truth each market names, and what happens if it disagrees or is late;
- ties, overtime, recounts, withdrawals, postponements, cancellations and early settlement.
If any such case breaks the relation, answer none.

Confidence is your probability, from 0 to 1, that the relation you chose is right. Quote the
evidence: short spans copied exactly, character for character, from each market's question or
rules. Quotes that are not verbatim are discarded. For any relation other than none, give at
least one quote from each market. Keep the reasoning to one or two sentences, naming the case
you checked hardest.
"""

JUDGEMENT_SCHEMA: dict[str, object] = {
    "type": "object",
    "properties": {
        "relation": {
            "type": "string",
            "enum": ["a_implies_b", "b_implies_a", "equivalent", "excludes", "none"],
        },
        "confidence": {"type": "number"},
        "evidence_a": {"type": "array", "items": {"type": "string"}},
        "evidence_b": {"type": "array", "items": {"type": "string"}},
        "reasoning": {"type": "string"},
    },
    "required": ["relation", "confidence", "evidence_a", "evidence_b", "reasoning"],
    "additionalProperties": False,
}


class LinkJudgement(BaseModel):
    """The model's answer, validated again here: structured outputs fix the shape, not ranges."""

    relation: Literal["a_implies_b", "b_implies_a", "equivalent", "excludes", "none"]
    confidence: float = Field(ge=0, le=1)
    evidence_a: list[str]
    evidence_b: list[str]
    reasoning: str


def _describe(tag: str, market: Market) -> str:
    closes = market.close_ts.strftime("%Y-%m-%d %H:%M UTC")
    return (
        f"Market {tag} ({market.venue}, closes {closes})\n"
        f"Question: {market.question}\n"
        f"Rules:\n{market.rules_text}"
    )


def pair_prompt(a: Market, b: Market) -> str:
    """The user message for one pair: both markets in full, A first."""
    return f"{_describe('A', a)}\n\n{_describe('B', b)}"


def _normalised(text: str) -> str:
    """Lower case with runs of whitespace collapsed, so line wrapping cannot fail a quote."""
    return re.sub(r"\s+", " ", text).strip().casefold()


def _all_found(quotes: list[str], market: Market) -> bool:
    source = _normalised(f"{market.question}\n{market.rules_text}")
    return all(_normalised(quote) in source for quote in quotes)


def evidence_holds(judgement: LinkJudgement, a: Market, b: Market) -> bool:
    """Every quote appears in its market's text, and a claimed link quotes both markets."""
    if not (_all_found(judgement.evidence_a, a) and _all_found(judgement.evidence_b, b)):
        return False
    if judgement.relation == "none":
        return True
    return bool(judgement.evidence_a) and bool(judgement.evidence_b)
