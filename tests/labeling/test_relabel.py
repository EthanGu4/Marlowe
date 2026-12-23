from collections.abc import Iterator
from datetime import UTC, datetime

from marlowe.labeling.relabel import matching_labels, run_relabeling
from marlowe.links.pair_relation import PairRelation
from marlowe.market_data import Venue
from marlowe.store.labels import Label
from tests.factories import make_market

THEN = datetime(2026, 12, 23, 20, 0, tzinfo=UTC)
NOW = datetime(2026, 12, 24, 9, 0, tzinfo=UTC)
DIMON = make_market(id="kalshi:DIMON", question="Will the Senate subpoena Jamie Dimon?")
BLANCHE = make_market(
    id="polymarket:BLANCHE", venue=Venue.POLYMARKET, question="Senate subpoenas Todd Blanche?"
)
VIRGINIA = make_market(id="kalshi:VA", question="Virginia data center moratorium?")
MARKETS = {market.id: market for market in (DIMON, BLANCHE, VIRGINIA)}


def _label(a: str, b: str, relation: PairRelation) -> Label:
    return Label(a, b, "old-a", "old-b", relation, "human", THEN)


SUBPOENA = _label("kalshi:DIMON", "polymarket:BLANCHE", PairRelation.EQUIVALENT)
MORATORIUM = _label("kalshi:VA", "polymarket:BLANCHE", PairRelation.NONE)


def _run(labels: list[Label], answers: list[str]) -> tuple[int, list[Label], str]:
    replies: Iterator[str] = iter(answers)
    saved: list[Label] = []
    shown: list[str] = []
    count = run_relabeling(
        labels,
        MARKETS,
        ask=lambda prompt: next(replies),
        show=shown.append,
        save=saved.append,
        now=lambda: NOW,
    )
    return count, saved, "\n".join(shown)


def test_search_matches_either_market_in_any_case() -> None:
    assert matching_labels([SUBPOENA, MORATORIUM], MARKETS, "jamie DIMON") == [SUBPOENA]
    assert matching_labels([SUBPOENA, MORATORIUM], MARKETS, "blanche") == [SUBPOENA, MORATORIUM]
    assert matching_labels([SUBPOENA], MARKETS, "Musk") == []


def test_a_new_answer_replaces_the_label_and_notes_the_old_one() -> None:
    count, saved, shown = _run([SUBPOENA], ["5"])
    assert count == 1
    assert "your answer: equivalent" in shown
    (label,) = saved
    assert label.relation is PairRelation.NONE
    assert label.note == "relabeled from equivalent"
    assert (label.rules_hash_a, label.rules_hash_b) == (DIMON.rules_hash, BLANCHE.rules_hash)
    assert label.labeled_ts == NOW


def test_enter_or_the_same_answer_keeps_the_label() -> None:
    count, saved, _ = _run([SUBPOENA, MORATORIUM], ["", "5"])
    assert count == 0
    assert saved == []


def test_quitting_stops_before_later_labels() -> None:
    count, saved, _ = _run([SUBPOENA, MORATORIUM], ["q"])
    assert (count, saved) == (0, [])
