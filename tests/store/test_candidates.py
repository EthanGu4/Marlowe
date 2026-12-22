from pathlib import Path

from marlowe.clock import utc_now
from marlowe.links.candidates import CandidatePair
from marlowe.store.candidates import load_candidates, replace_candidates
from marlowe.store.db import connect_research

FIRST = CandidatePair("kalshi:A", "polymarket:B", 0.91, True)
SECOND = CandidatePair("kalshi:A", "kalshi:C", 0.95, False)


def test_candidates_round_trip_in_priority_order(tmp_path: Path) -> None:
    research = connect_research(tmp_path / "research.duckdb")
    replace_candidates(research, [FIRST, SECOND], utc_now())
    assert load_candidates(research) == [FIRST, SECOND]
    assert load_candidates(research, limit=1) == [FIRST]


def test_a_new_run_replaces_the_queue(tmp_path: Path) -> None:
    research = connect_research(tmp_path / "research.duckdb")
    replace_candidates(research, [FIRST, SECOND], utc_now())
    replace_candidates(research, [SECOND], utc_now())
    assert load_candidates(research) == [SECOND]
