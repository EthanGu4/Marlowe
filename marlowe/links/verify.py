"""Check that two markets' resolution rules agree, apart from the detail that sets them apart.

Markets in one venue event are usually written from one template: two ladder rungs differ only
in the strike ("at least 50,000 yards" vs "at least 60,000 yards"), two candidates only in the
name. The check compares question plus rules word by word and accepts only differences made
of words from the two markets' own outcome labels: just their numbers for ladder rungs
("50,000+ passing yards"), also their names for candidates ("Gavin Newsom"). Anything else
(another player, source, date or edge case) leaves the link unverified for human review.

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


def _differing_tokens(
    tokens_a: tuple[str, ...], tokens_b: tuple[str, ...]
) -> tuple[list[str], list[str]]:
    """Tokens of each sequence that the other lacks, in order, via a word-level diff."""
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


@dataclass(frozen=True)
class MarketTerms:
    """A market's question and rules as words, with and without its own label's words.

    Two template-made markets agree exactly when their skeletons (the words left after each
    removes its own label words) are equal. Building terms once per market makes checking a
    pair a tuple comparison, which matters for events with hundreds of markets.
    """

    label: str
    words: tuple[str, ...]
    skeleton: tuple[str, ...]
    allowed: frozenset[str]

    @classmethod
    def of(cls, market: Market, *, allow_names: bool) -> "MarketTerms":
        """With ``allow_names`` false only the label's numbers may differ (ladder rungs)."""
        label_words = set(_tokens(market.outcome_label))
        allowed = frozenset(
            label_words if allow_names else {word for word in label_words if word.isdigit()}
        )
        words = tuple(_tokens(f"{market.question}\n{market.rules_text}"))
        skeleton = tuple(word for word in words if word not in allowed)
        return cls(market.outcome_label, words, skeleton, allowed)


def compare_terms(terms_a: MarketTerms, terms_b: MarketTerms) -> RulesCheck:
    """Agree only if the terms differ, and differ solely in words from the outcome labels.

    Identical terms do not count: then nothing written says what separates the two markets.
    """
    if terms_a.words == terms_b.words:
        return RulesCheck(False, "terms are identical, so they do not state what differs")
    if terms_a.skeleton == terms_b.skeleton:
        return RulesCheck(
            True, f"terms match apart from the labels {terms_a.label!r} / {terms_b.label!r}"
        )
    # Slow path, only for pairs that fail: a word diff to show a reviewer what differs.
    only_a, only_b = _differing_tokens(terms_a.words, terms_b.words)
    allowed = terms_a.allowed | terms_b.allowed
    unexplained = [token for token in only_a + only_b if token not in allowed]
    return RulesCheck(False, f"terms also differ in: {_shorten(unexplained or only_a + only_b)}")


def check_template_rules(market_a: Market, market_b: Market, *, allow_names: bool) -> RulesCheck:
    """Compare two markets' terms; see ``MarketTerms`` and ``compare_terms``."""
    return compare_terms(
        MarketTerms.of(market_a, allow_names=allow_names),
        MarketTerms.of(market_b, allow_names=allow_names),
    )
