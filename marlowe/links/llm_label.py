"""LLM labeling of candidate pairs through the Message Batches API, under a hard spending cap.

Batches cost half the normal price and usually finish within the hour, which suits a study
that runs overnight. Pairs go in queue order, a small batch at a time. Before each batch the
cap is checked against money already spent, plus the worst case of every uncollected batch,
plus the worst case of the new one (see ``llm_cost``), so the cap holds even if a run dies
halfway. A run first collects any batch an earlier run left behind.

The venue-facing details (the SDK) live in ``llm_client``; this module only sees the small
``BatchClient`` protocol, so tests replace the API with a fake.
"""

import logging
import time
import uuid
from collections import deque
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

import duckdb
from pydantic import ValidationError

from marlowe.clock import utc_now
from marlowe.links.candidates import CandidatePair
from marlowe.links.llm_cost import TokenPrices, TokenUsage, usage_cost, worst_case_cost
from marlowe.links.llm_prompt import (
    JUDGEMENT_SCHEMA,
    PROMPT_VERSION,
    SYSTEM_PROMPT,
    LinkJudgement,
    evidence_holds,
    pair_prompt,
)
from marlowe.market_data import Market
from marlowe.money import Micros
from marlowe.store import llm as store
from marlowe.store.llm import JudgementRecord, PairRequest

logger = logging.getLogger(__name__)

# Stop reasons that leave no usable answer, though the request was billed.
_UNANSWERED = {
    "refusal": store.REFUSED,
    "max_tokens": store.TRUNCATED,
    "model_context_window_exceeded": store.TRUNCATED,
    "schema_enforcement_failed": store.INVALID,
}


@dataclass(frozen=True)
class LlmPlan:
    """How to call the model, and the most the whole labeling effort may spend."""

    model: str
    effort: str
    max_tokens: int
    batch_size: int
    overhead_tokens: int
    poll_seconds: float
    budget: Micros
    prices: TokenPrices


@dataclass(frozen=True)
class BatchRequest:
    custom_id: str
    params: dict[str, object]


@dataclass(frozen=True)
class BatchResult:
    """One request's outcome: ``succeeded``, ``errored``, ``canceled`` or ``expired``."""

    custom_id: str
    outcome: str
    stop_reason: str | None = None
    text: str | None = None
    usage: TokenUsage | None = None
    error: str | None = None


class BatchClient(Protocol):
    """The three Message Batches calls the runner needs."""

    def submit(self, requests: Sequence[BatchRequest]) -> str: ...

    def has_ended(self, batch_id: str) -> bool: ...

    def results(self, batch_id: str) -> Iterable[BatchResult]: ...


@dataclass
class RunSummary:
    sent: int = 0
    collected: int = 0
    stopped_by_budget: bool = False


def request_params(plan: LlmPlan, prompt: str) -> dict[str, object]:
    """One Messages request. The system prompt is identical for every pair, so it is cached."""
    return {
        "model": plan.model,
        "max_tokens": plan.max_tokens,
        "system": [{"type": "text", "text": SYSTEM_PROMPT, "cache_control": {"type": "ephemeral"}}],
        "messages": [{"role": "user", "content": prompt}],
        "output_config": {
            "effort": plan.effort,
            "format": {"type": "json_schema", "schema": JUDGEMENT_SCHEMA},
        },
    }


def interpret(
    result: BatchResult, a: Market | None, b: Market | None, prices: TokenPrices
) -> JudgementRecord:
    """Turn one batch result into a stored judgement, checking the answer on the way."""
    if result.outcome != "succeeded" or result.usage is None:
        return JudgementRecord(result.custom_id, store.FAILED, error=result.error or result.outcome)
    cost = usage_cost(result.usage, prices)
    unanswered = _UNANSWERED.get(result.stop_reason or "")
    if unanswered is not None or result.text is None:
        return JudgementRecord(
            result.custom_id,
            unanswered or store.INVALID,
            error=f"stop reason {result.stop_reason}",
            usage=result.usage,
            cost=cost,
        )
    try:
        judgement = LinkJudgement.model_validate_json(result.text)
    except ValidationError as error:
        return JudgementRecord(
            result.custom_id,
            store.INVALID,
            response_json=result.text,
            error=str(error)[:500],
            usage=result.usage,
            cost=cost,
        )
    return JudgementRecord(
        result.custom_id,
        store.SUCCEEDED,
        relation=judgement.relation,
        confidence=judgement.confidence,
        evidence_ok=evidence_holds(judgement, a, b) if a and b else None,
        response_json=result.text,
        usage=result.usage,
        cost=cost,
    )


def _collect(
    research: duckdb.DuckDBPyConnection,
    client: BatchClient,
    batch_id: str,
    markets: Mapping[str, Market],
    plan: LlmPlan,
    *,
    sleep: Callable[[float], None],
    now: Callable[[], datetime],
) -> int:
    """Wait for a batch to end, then store every answer; return how many came back."""
    while not client.has_ended(batch_id):
        logger.info("Batch %s still running; checking again in %.0fs", batch_id, plan.poll_seconds)
        sleep(plan.poll_seconds)
    requests = {
        request.custom_id: request for request in store.pending_requests(research, batch_id)
    }
    records = []
    for result in client.results(batch_id):
        request = requests.get(result.custom_id)
        if request is None:
            continue  # not ours, or already stored
        a, b = markets.get(request.market_a), markets.get(request.market_b)
        records.append(interpret(result, a, b, plan.prices))
    store.record_results(research, batch_id, records, now())
    succeeded = sum(record.status == store.SUCCEEDED for record in records)
    logger.info("Batch %s: %d answers, %d usable", batch_id, len(records), succeeded)
    return len(records)


def run_llm_labeling(
    research: duckdb.DuckDBPyConnection,
    queue: Sequence[CandidatePair],
    markets: Mapping[str, Market],
    client: BatchClient,
    plan: LlmPlan,
    *,
    limit: int,
    sleep: Callable[[float], None] = time.sleep,
    now: Callable[[], datetime] = utc_now,
    new_id: Callable[[], str] = lambda: uuid.uuid4().hex,
) -> RunSummary:
    """Judge up to ``limit`` new pairs from the front of ``queue`` without passing the budget."""
    summary = RunSummary()
    for batch_id in store.uncollected_batches(research):
        logger.info("Collecting batch %s left by an earlier run", batch_id)
        summary.collected += _collect(
            research, client, batch_id, markets, plan, sleep=sleep, now=now
        )

    judged = store.judged_pairs(research, plan.model, PROMPT_VERSION)
    todo: deque[tuple[Market, Market]] = deque()
    for pair in queue:
        a, b = markets.get(pair.market_a), markets.get(pair.market_b)
        if a and b and (a.id, b.id, a.rules_hash, b.rules_hash) not in judged:
            todo.append((a, b))

    while todo and summary.sent < limit:
        room = plan.budget - store.committed_spend(research)
        requests: list[BatchRequest] = []
        pairs: list[PairRequest] = []
        reserved = 0
        while todo and len(requests) < min(plan.batch_size, limit - summary.sent):
            a, b = todo[0]
            prompt = pair_prompt(a, b)
            prompt_bytes = len((SYSTEM_PROMPT + prompt).encode("utf-8"))
            worst = worst_case_cost(
                prompt_bytes, plan.overhead_tokens, plan.max_tokens, plan.prices
            )
            if reserved + worst > room:
                break
            todo.popleft()
            custom_id = new_id()
            requests.append(BatchRequest(custom_id, request_params(plan, prompt)))
            pairs.append(PairRequest(custom_id, a.id, b.id, a.rules_hash, b.rules_hash))
            reserved += worst
        if not requests:
            summary.stopped_by_budget = True
            logger.info("Stopping: the next pair could pass the budget")
            break
        batch_id = client.submit(requests)
        store.record_batch(
            research,
            batch_id=batch_id,
            model=plan.model,
            prompt_version=PROMPT_VERSION,
            requests=pairs,
            reserved=Micros(reserved),
            submitted_ts=now(),
        )
        logger.info("Submitted batch %s with %d pairs", batch_id, len(requests))
        summary.sent += len(requests)
        summary.collected += _collect(
            research, client, batch_id, markets, plan, sleep=sleep, now=now
        )
    return summary
