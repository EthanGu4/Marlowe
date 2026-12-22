"""Check that two markets' resolution rules agree, apart from the detail that sets them apart.

Markets in one venue event are usually written from one template: two ladder rungs differ only
in the strike ("at least 50,000 yards" vs "at least 60,000 yards"), two candidates only in the
name. The check diffs question plus rules word by word and accepts only differences made of
words from the two markets' own outcome labels: just their numbers for ladder rungs ("50,000+
passing yards"), also their names for candidates ("Gavin Newsom"). Anything else (another
player, source, date or edge case) leaves the link unverified for human review.

The question is included because some venues keep the distinguishing detail there: Polymarket
candidate markets share one description that says only "the named individual".
"""

import re
from dataclasses import dataclass
from difflib import SequenceMatcher

from marlowe.market_data import Market

_TOKEN = re.compile(r"\w+")
_MAX_EVIDENCE_TOKENS = 12


@dataclass(frozen=True)
class RulesCheck:
    """Whether the rules agree, and a short human-readable reason."""

    agree: bool
    evidence: str


def _tokens(text: str) -> list[str]:
    return [token.lower() for token in _TOKEN.findall(text)]


def _differing_tokens(text_a: str, text_b: str) -> tuple[list[str], list[str]]:
    """Tokens of each text that the other text lacks, in order, via a word-level diff."""
    tokens_a, tokens_b = _tokens(text_a), _tokens(text_b)
    only_a: list[str] = []
    only_b: list[str] = []
    matcher = SequenceMatcher(None, tokens_a, tokens_b, autojunk=False)
    for tag, a_start, a_end, b_start, b_end in matcher.get_opcodes():
        if tag != "equal":
            only_a.extend(tokens_a[a_start:a_end])
            only_b.extend(tokens_b[b_start:b_end])
    return only_a, only_b


def _shorten(tokens: list[str]) -> str:
    text = " ".join(tokens[:_MAX_EVIDENCE_TOKENS])
    return text + " ..." if len(tokens) > _MAX_EVIDENCE_TOKENS else text


def _terms(market: Market) -> str:
    return f"{market.question}\n{market.rules_text}"


def _label_words(market: Market, allow_names: bool) -> set[str]:
    words = set(_tokens(market.outcome_label))
    return words if allow_names else {word for word in words if word.isdigit()}


def check_template_rules(market_a: Market, market_b: Market, *, allow_names: bool) -> RulesCheck:
    """Agree only if question and rules differ solely in words from the outcome labels.

    With ``allow_names`` false only the labels' numbers may differ, as between two rungs of
    one ladder. Identical texts do not count: then nothing says what separates the markets.
    """
    only_a, only_b = _differing_tokens(_terms(market_a), _terms(market_b))
    if not only_a and not only_b:
        return RulesCheck(False, "terms are identical, so they do not state what differs")
    allowed = _label_words(market_a, allow_names) | _label_words(market_b, allow_names)
    unexplained = [token for token in only_a + only_b if token not in allowed]
    if unexplained:
        return RulesCheck(False, f"terms also differ in: {_shorten(unexplained)}")
    return RulesCheck(True, f"terms match apart from: {_shorten(only_a)} vs {_shorten(only_b)}")
