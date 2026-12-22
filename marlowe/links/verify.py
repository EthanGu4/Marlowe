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

from marlowe.market_data import Market

_TOKEN = re.compile(r"\w+")
_EVIDENCE_WINDOW = 6  # words of context shown when terms differ


@dataclass(frozen=True)
class RulesCheck:
    """Whether the rules agree, and a short human-readable reason."""

    agree: bool
    evidence: str


def _tokens(text: str) -> list[str]:
    return [token.lower() for token in _TOKEN.findall(text)]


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
    return RulesCheck(False, f"terms also differ near: {_first_divergence(terms_a, terms_b)}")


def _first_divergence(terms_a: MarketTerms, terms_b: MarketTerms) -> str:
    """The words where the two skeletons first part ways, for a reviewer. Linear time."""
    words_a, words_b = terms_a.skeleton, terms_b.skeleton
    pairs = zip(words_a, words_b, strict=False)  # stops at the shorter skeleton
    start = next((i for i, (x, y) in enumerate(pairs) if x != y), min(len(words_a), len(words_b)))
    end = start + _EVIDENCE_WINDOW
    return f"{' '.join(terms_a.skeleton[start:end])!r} vs {' '.join(terms_b.skeleton[start:end])!r}"


def check_template_rules(market_a: Market, market_b: Market, *, allow_names: bool) -> RulesCheck:
    """Compare two markets' terms; see ``MarketTerms`` and ``compare_terms``."""
    return compare_terms(
        MarketTerms.of(market_a, allow_names=allow_names),
        MarketTerms.of(market_b, allow_names=allow_names),
    )
