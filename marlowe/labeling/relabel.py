"""Correcting hand labels: find labeled pairs by text and answer them again.

The labeler only shows pairs that have no label yet, so a slip needs its own path back. The
person searches for a pair by any words in either market's event, question or outcome, sees
both markets in full with the earlier answer, and either keeps it (Enter) or picks a new one.
A changed label notes what it replaced, so a writeup can say how many labels were revised.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import datetime

from marlowe.labeling.session import KEYS, PROMPT, QUIT, WIDTH, describe_market, read_answer
from marlowe.market_data import Market
from marlowe.store.labels import Label

KEEP_PROMPT = f"{PROMPT}  [Enter] keep"


def _searchable(market: Market) -> str:
    return f"{market.event_title}\n{market.question}\n{market.outcome_label}".casefold()


def matching_labels(
    labels: Sequence[Label], markets: Mapping[str, Market], text: str
) -> list[Label]:
    """Labels whose market A or B mentions ``text`` (any case) in its event, question or outcome."""
    needle = text.casefold()
    found = []
    for label in labels:
        pair = (markets.get(label.market_a), markets.get(label.market_b))
        if any(market is not None and needle in _searchable(market) for market in pair):
            found.append(label)
    return found


def revised_label(label: Label, answer: str, a: Market, b: Market, now: datetime) -> Label:
    """The new label, judged against the rules just shown, noting the answer it replaces."""
    return replace(
        label,
        relation=KEYS[answer],
        rules_hash_a=a.rules_hash,
        rules_hash_b=b.rules_hash,
        labeled_ts=now,
        note=f"relabeled from {label.relation}",
    )


def run_relabeling(
    labels: Sequence[Label],
    markets: Mapping[str, Market],
    *,
    ask: Callable[[str], str],
    show: Callable[[str], None],
    save: Callable[[Label], None],
    now: Callable[[], datetime],
) -> int:
    """Show each label again; save the ones the person changes. Return how many changed."""
    changed = 0
    rule = "-" * WIDTH
    for position, label in enumerate(labels, start=1):
        a, b = markets.get(label.market_a), markets.get(label.market_b)
        if a is None or b is None:
            show(f"Skipping {label.market_a} / {label.market_b}: no longer in the markets export")
            continue
        header = f"Label {position} of {len(labels)}   your answer: {label.relation}"
        show(
            "\n".join(
                ["", rule, header, rule, describe_market("A", a), "", describe_market("B", b), rule]
            )
        )
        answer = read_answer(ask, KEEP_PROMPT, allow_blank=True)
        if answer == QUIT:
            break
        if answer == "" or KEYS[answer] is label.relation:
            continue
        save(revised_label(label, answer, a, b, now()))
        changed += 1
    return changed
