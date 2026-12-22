from collections.abc import Iterator
from datetime import UTC, datetime

from marlowe.labeling.session import describe_market, run_labeling
from marlowe.links.candidates import CandidatePair
from marlowe.links.pair_relation import PairRelation
from marlowe.market_data import Venue
from marlowe.store.labels import Label
from tests.factories import make_market

NOW = datetime(2026, 12, 22, 18, 0, tzinfo=UTC)
TITLE = make_market(id="kalshi:TITLE", question="Lakers win the title", rules_text="If Lakers win.")
FINAL = make_market(
    id="polymarket:FINAL", venue=Venue.POLYMARKET, question="Lakers reach the final"
)
OTHER = make_market(id="kalshi:OTHER", question="Knicks win the title")
MARKETS = {market.id: market for market in (TITLE, FINAL, OTHER)}
PAIRS = [
    CandidatePair("kalshi:TITLE", "polymarket:FINAL", 0.9, True),
    CandidatePair("kalshi:OTHER", "kalshi:TITLE", 0.8, False),
]


def _run(answers: list[str], pairs: list[CandidatePair] = PAIRS) -> tuple[int, list[Label], str]:
    replies: Iterator[str] = iter(answers)
    saved: list[Label] = []
    shown: list[str] = []
    count = run_labeling(
        pairs,
        MARKETS,
        ask=lambda prompt: next(replies),
        show=shown.append,
        save=saved.append,
        now=lambda: NOW,
    )
    return count, saved, "\n".join(shown)


def test_records_each_answer_against_the_rules_shown() -> None:
    count, saved, _ = _run(["1", "5"])
    assert count == 2
    assert saved[0] == Label(
        "kalshi:TITLE",
        "polymarket:FINAL",
        TITLE.rules_hash,
        FINAL.rules_hash,
        PairRelation.A_IMPLIES_B,
        "human",
        NOW,
    )
    assert saved[1].relation is PairRelation.NONE


def test_asks_again_after_an_invalid_key() -> None:
    _, saved, _ = _run(["x", "", " 3 ", "u"])
    assert [label.relation for label in saved] == [PairRelation.EQUIVALENT, PairRelation.UNSURE]


def test_quitting_stops_without_saving() -> None:
    count, saved, _ = _run(["2", "q"])
    assert count == 1
    assert [label.relation for label in saved] == [PairRelation.B_IMPLIES_A]


def test_shows_both_markets_in_full() -> None:
    _, _, shown = _run(["5", "q"])
    assert "A  kalshi:TITLE" in shown
    assert "B  polymarket:FINAL" in shown
    assert "If Lakers win." in shown
    assert "Pair 1 of 2" in shown


def test_skips_pairs_whose_markets_are_gone() -> None:
    gone = [CandidatePair("kalshi:GONE", "kalshi:TITLE", 0.9, False), PAIRS[0]]
    count, _, shown = _run(["1"], gone)
    assert count == 1
    assert "no longer in the markets export" in shown


def test_market_description_wraps_each_rules_paragraph() -> None:
    market = make_market(rules_text="First paragraph.\n\nSecond paragraph.")
    text = describe_market("A", market)
    assert "   First paragraph.\n   Second paragraph." in text
    assert "closes 2027-06-30 00:00 UTC" in text
