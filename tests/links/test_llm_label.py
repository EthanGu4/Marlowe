import json
from collections.abc import Iterable, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from fractions import Fraction
from itertools import count
from pathlib import Path

import duckdb
import pytest

from marlowe.links.candidates import CandidatePair
from marlowe.links.llm_cost import TokenPrices, TokenUsage, worst_case_cost
from marlowe.links.llm_label import (
    BatchRequest,
    BatchResult,
    LlmPlan,
    interpret,
    request_params,
    run_llm_labeling,
)
from marlowe.links.llm_prompt import SYSTEM_PROMPT, pair_prompt
from marlowe.market_data import Market, Venue
from marlowe.money import Micros
from marlowe.store import llm as store
from marlowe.store.db import connect_research
from tests.factories import make_market

NOW = datetime(2026, 12, 22, 18, 0, tzinfo=UTC)
PRICES = TokenPrices(Fraction(4), Fraction(20), Fraction(5), Fraction(1, 5), Fraction(1, 2))
USAGE = TokenUsage(input_tokens=1_000, output_tokens=500, cache_write_tokens=0, cache_read_tokens=0)
PLAN = LlmPlan(
    model="claude-opus-5-5",
    effort="medium",
    max_tokens=4_000,
    batch_size=2,
    overhead_tokens=1_500,
    poll_seconds=30,
    budget=Micros(10_000_000),
    prices=PRICES,
)
TITLE = make_market(id="kalshi:TITLE", rules_text="If the Lakers win the 2027 Finals.")
FINAL = make_market(
    id="polymarket:FINAL", venue=Venue.POLYMARKET, rules_text="If the Lakers play the Finals."
)
OTHER = make_market(id="kalshi:OTHER", rules_text="If the Knicks win the 2027 Finals.")
MARKETS = {market.id: market for market in (TITLE, FINAL, OTHER)}
QUEUE = [
    CandidatePair("kalshi:TITLE", "polymarket:FINAL", 0.9, True),
    CandidatePair("kalshi:OTHER", "polymarket:FINAL", 0.8, True),
    CandidatePair("kalshi:OTHER", "kalshi:TITLE", 0.7, False),
]
LINK = json.dumps(
    {
        "relation": "a_implies_b",
        "confidence": 0.9,
        "evidence_a": ["win the 2027 Finals"],
        "evidence_b": ["play the Finals"],
        "reasoning": "Winning requires playing.",
    }
)


def _answer(custom_id: str, text: str = LINK, stop_reason: str = "end_turn") -> BatchResult:
    return BatchResult(custom_id, "succeeded", stop_reason=stop_reason, text=text, usage=USAGE)


BATCH_IDS = count(1)  # shared by every fake and run, so ids stay unique within a test
REQUEST_IDS = count(1)


class FakeBatches:
    """Answers every request with the same judgement, and records what it was sent."""

    def __init__(self, polls_before_done: int = 0) -> None:
        self.batches: dict[str, list[BatchRequest]] = {}
        self.polls_before_done = polls_before_done
        self._polls: dict[str, int] = {}

    def submit(self, requests: Sequence[BatchRequest]) -> str:
        batch_id = f"batch{next(BATCH_IDS)}"
        self.batches[batch_id] = list(requests)
        return batch_id

    def has_ended(self, batch_id: str) -> bool:
        self._polls[batch_id] = self._polls.get(batch_id, 0) + 1
        return self._polls[batch_id] > self.polls_before_done

    def results(self, batch_id: str) -> Iterable[BatchResult]:
        return [_answer(request.custom_id) for request in self.batches[batch_id]]


@pytest.fixture
def research(tmp_path: Path) -> duckdb.DuckDBPyConnection:
    return connect_research(tmp_path / "research.duckdb")


def _run(
    research: duckdb.DuckDBPyConnection,
    client: FakeBatches,
    *,
    plan: LlmPlan = PLAN,
    limit: int = 10,
    markets: dict[str, Market] = MARKETS,
) -> tuple[int, int, bool, list[float]]:
    sleeps: list[float] = []
    summary = run_llm_labeling(
        research,
        QUEUE,
        markets,
        client,
        plan,
        limit=limit,
        sleep=sleeps.append,
        now=lambda: NOW,
        new_id=lambda: f"req{next(REQUEST_IDS)}",
    )
    return summary.sent, summary.collected, summary.stopped_by_budget, sleeps


def test_request_uses_the_schema_effort_and_cached_system_prompt() -> None:
    params = request_params(PLAN, "Market A ...")
    assert params["model"] == "claude-opus-5-5"
    assert params["output_config"]["effort"] == "medium"  # type: ignore[index]
    assert params["output_config"]["format"]["type"] == "json_schema"  # type: ignore[index]
    assert params["system"][0]["cache_control"] == {"type": "ephemeral"}  # type: ignore[index]
    assert "fallbacks" not in params  # the Batches API rejects server-side fallbacks


def test_a_valid_answer_is_stored_with_its_cost_and_evidence_check() -> None:
    record = interpret(_answer("r1"), TITLE, FINAL, PRICES)
    assert record.status == store.SUCCEEDED
    assert record.relation == "a_implies_b"
    assert record.evidence_ok is True
    assert record.cost == 7_000


def test_an_answer_quoting_text_that_is_not_there_fails_the_evidence_check() -> None:
    elsewhere = make_market(id="kalshi:ELSEWHERE", rules_text="If the Lakers lose in round one.")
    assert interpret(_answer("r1"), elsewhere, FINAL, PRICES).evidence_ok is False


@pytest.mark.parametrize(
    ("stop_reason", "status"),
    [("refusal", store.REFUSED), ("max_tokens", store.TRUNCATED)],
)
def test_billed_requests_without_an_answer_still_cost_money(stop_reason: str, status: str) -> None:
    record = interpret(_answer("r1", stop_reason=stop_reason), TITLE, FINAL, PRICES)
    assert record.status == status
    assert record.cost == 7_000
    assert record.relation is None


def test_a_malformed_answer_is_invalid_but_billed() -> None:
    record = interpret(_answer("r1", text='{"relation": "maybe"}'), TITLE, FINAL, PRICES)
    assert record.status == store.INVALID
    assert record.cost == 7_000


def test_errored_requests_are_failed_and_free() -> None:
    record = interpret(BatchResult("r1", "errored", error="overloaded"), TITLE, FINAL, PRICES)
    assert record.status == store.FAILED
    assert record.cost == 0


def test_sends_the_queue_in_batches_and_stores_every_answer(
    research: duckdb.DuckDBPyConnection,
) -> None:
    client = FakeBatches(polls_before_done=1)
    sent, collected, stopped, sleeps = _run(research, client)
    assert (sent, collected, stopped) == (3, 3, False)
    assert [len(batch) for batch in client.batches.values()] == [2, 1]
    assert sleeps == [30, 30]  # each batch was polled once while running
    judgements = store.load_judgements(research, "claude-opus-5-5", "v1")
    assert len(judgements) == 3
    assert store.committed_spend(research) == 3 * 7_000


def test_cached_pairs_are_not_sent_again(research: duckdb.DuckDBPyConnection) -> None:
    _run(research, FakeBatches(), limit=2)
    client = FakeBatches()
    sent, _, _, _ = _run(research, client)
    assert sent == 1
    [batch] = client.batches.values()
    assert "Knicks" in str(batch[0].params["messages"])


def test_a_pair_whose_rules_changed_is_judged_again(research: duckdb.DuckDBPyConnection) -> None:
    _run(research, FakeBatches())
    edited = make_market(id="kalshi:TITLE", rules_text="If the Lakers win the 2027 NBA Finals.")
    sent, _, _, _ = _run(research, FakeBatches(), markets={**MARKETS, "kalshi:TITLE": edited})
    assert sent == 2  # both pairs that include the edited market


def _worst_case() -> Micros:
    prompt_bytes = len((SYSTEM_PROMPT + pair_prompt(TITLE, FINAL)).encode("utf-8"))
    return worst_case_cost(prompt_bytes, PLAN.overhead_tokens, PLAN.max_tokens, PRICES)


def test_a_batch_holds_only_what_the_budget_can_cover_at_worst(
    research: duckdb.DuckDBPyConnection,
) -> None:
    # Room for one worst case but not two: every batch carries a single pair, even though
    # batches of two are allowed, and real spend never passes the budget.
    plan = replace(PLAN, budget=Micros(_worst_case() * 3 // 2))
    client = FakeBatches()
    sent, _, _, _ = _run(research, client, plan=plan)
    assert sent == 3
    assert [len(batch) for batch in client.batches.values()] == [1, 1, 1]
    assert store.committed_spend(research) <= plan.budget


def test_sends_nothing_when_even_one_request_might_not_fit(
    research: duckdb.DuckDBPyConnection,
) -> None:
    plan = replace(PLAN, budget=Micros(_worst_case() - 1))
    client = FakeBatches()
    sent, _, stopped, _ = _run(research, client, plan=plan)
    assert (sent, stopped) == (0, True)
    assert client.batches == {}


def test_collects_a_batch_an_earlier_run_left_behind(research: duckdb.DuckDBPyConnection) -> None:
    client = FakeBatches()
    client.batches["old"] = [BatchRequest("left1", {})]
    store.record_batch(
        research,
        batch_id="old",
        model="claude-opus-5-5",
        prompt_version="v1",
        requests=[store.PairRequest("left1", "kalshi:TITLE", "polymarket:FINAL", "x", "y")],
        reserved=Micros(40_000),
        submitted_ts=NOW,
    )
    sent, collected, _, _ = _run(research, client, limit=0)
    assert (sent, collected) == (0, 1)
    assert store.uncollected_batches(research) == []
