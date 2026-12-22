"""The Anthropic SDK behind ``llm_label.BatchClient``: submit, poll and read Message Batches.

Kept thin on purpose: everything worth testing (prompt, parsing, budget) lives elsewhere and
runs against a fake. Credentials come from ``ANTHROPIC_API_KEY`` (in ``.env`` or the
environment) or, if that is unset, from an ``ant auth login`` profile; the key is never logged.
"""

from collections.abc import Iterator, Sequence
from typing import cast

import anthropic
from anthropic.types.message_create_params import MessageCreateParamsNonStreaming
from anthropic.types.messages import MessageBatchIndividualResponse
from anthropic.types.messages.batch_create_params import Request

from marlowe.links.llm_cost import TokenUsage
from marlowe.links.llm_label import BatchRequest, BatchResult


class AnthropicBatchClient:
    """Message Batches through the official SDK, which retries transient errors itself."""

    def __init__(self, api_key: str | None) -> None:
        self._client = anthropic.Anthropic(api_key=api_key) if api_key else anthropic.Anthropic()

    def submit(self, requests: Sequence[BatchRequest]) -> str:
        batch = self._client.messages.batches.create(
            requests=[
                Request(
                    custom_id=request.custom_id,
                    params=cast(MessageCreateParamsNonStreaming, request.params),
                )
                for request in requests
            ]
        )
        return batch.id

    def has_ended(self, batch_id: str) -> bool:
        return self._client.messages.batches.retrieve(batch_id).processing_status == "ended"

    def results(self, batch_id: str) -> Iterator[BatchResult]:
        for response in self._client.messages.batches.results(batch_id):
            yield _to_result(response)


def _to_result(response: MessageBatchIndividualResponse) -> BatchResult:
    result = response.result
    if result.type == "succeeded":
        message = result.message
        usage = message.usage
        text = next((block.text for block in message.content if block.type == "text"), None)
        return BatchResult(
            custom_id=response.custom_id,
            outcome="succeeded",
            stop_reason=message.stop_reason,
            text=text,
            usage=TokenUsage(
                input_tokens=usage.input_tokens,
                output_tokens=usage.output_tokens,
                cache_write_tokens=usage.cache_creation_input_tokens or 0,
                cache_read_tokens=usage.cache_read_input_tokens or 0,
            ),
        )
    if result.type == "errored":
        error = result.error.error
        return BatchResult(response.custom_id, "errored", error=f"{error.type}: {error.message}")
    return BatchResult(response.custom_id, result.type)
