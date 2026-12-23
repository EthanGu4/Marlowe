"""The terminal labeling loop behind ``marlowe label``.

Each pair is shown with both markets' full question and rules, since a link is only real if
the resolution rules agree. One keypress records the relation; ``q`` stops, and the next run
picks up where this one left off. Input and output are passed in, so tests drive it directly.
"""

import textwrap
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime

from marlowe.links.candidates import CandidatePair
from marlowe.links.pair_relation import PairRelation
from marlowe.market_data import Market
from marlowe.store.labels import HUMAN, Label

KEYS: dict[str, PairRelation] = {
    "1": PairRelation.A_IMPLIES_B,
    "2": PairRelation.B_IMPLIES_A,
    "3": PairRelation.EQUIVALENT,
    "4": PairRelation.EXCLUDES,
    "5": PairRelation.NONE,
    "u": PairRelation.UNSURE,
}
QUIT = "q"
PROMPT = (
    "[1] A implies B  [2] B implies A  [3] equivalent  [4] exclude each other  "
    "[5] no link  [u] unsure  [q] quit"
)
WIDTH = 100


def describe_market(tag: str, market: Market) -> str:
    """A market as the labeler sees it: venue, id, close time, question and full rules."""
    rules = "\n".join(
        textwrap.fill(paragraph, WIDTH, initial_indent="   ", subsequent_indent="   ")
        for paragraph in market.rules_text.splitlines()
        if paragraph.strip()
    )
    closes = market.close_ts.strftime("%Y-%m-%d %H:%M UTC")
    return f"{tag}  {market.id}   closes {closes}\n   {market.question}\n{rules}"


def describe_pair(position: int, total: int, pair: CandidatePair, a: Market, b: Market) -> str:
    venues = "cross-venue" if pair.cross_venue else "same venue"
    header = f"Pair {position} of {total}   (similarity {pair.similarity:.2f}, {venues})"
    rule = "-" * WIDTH
    return "\n".join(
        ["", rule, header, rule, describe_market("A", a), "", describe_market("B", b), rule]
    )


def read_answer(
    ask: Callable[[str], str], prompt: str = PROMPT, *, allow_blank: bool = False
) -> str:
    """Ask until the reply is a relation key or q (or blank, when ``allow_blank``)."""
    answer = ask(prompt).strip().lower()
    while answer not in KEYS and answer != QUIT and not (allow_blank and answer == ""):
        answer = ask("Press 1-5, u or q:").strip().lower()
    return answer


def run_labeling(
    queue: Sequence[CandidatePair],
    markets: Mapping[str, Market],
    *,
    ask: Callable[[str], str],
    show: Callable[[str], None],
    save: Callable[[Label], None],
    now: Callable[[], datetime],
) -> int:
    """Label pairs in order until the queue ends or the person quits; return how many."""
    saved = 0
    for position, pair in enumerate(queue, start=1):
        a, b = markets.get(pair.market_a), markets.get(pair.market_b)
        if a is None or b is None:
            show(f"Skipping {pair.market_a} / {pair.market_b}: no longer in the markets export")
            continue
        show(describe_pair(position, len(queue), pair, a, b))
        answer = read_answer(ask)
        if answer == QUIT:
            break
        save(
            Label(
                market_a=a.id,
                market_b=b.id,
                rules_hash_a=a.rules_hash,
                rules_hash_b=b.rules_hash,
                relation=KEYS[answer],
                labeler=HUMAN,
                labeled_ts=now(),
            )
        )
        saved += 1
    return saved
