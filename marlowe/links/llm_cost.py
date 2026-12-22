"""What LLM calls cost, in integer micro-dollars, and the most a request could cost.

A price of D dollars per million tokens is D micro-dollars per token, so a cost is just tokens
times price; it is rounded up so the ledger never understates spend.

The spending cap needs a bound *before* a request is sent. Input tokens never exceed the
prompt's UTF-8 byte count (a token covers at least one byte; English averages three to four),
plus a fixed allowance for what the API adds (the response schema). Output, thinking included,
is capped by ``max_tokens``. Pricing all input at the dearest input rate gives a safe ceiling.
"""

import math
from dataclasses import dataclass
from fractions import Fraction

from marlowe.money import Micros


@dataclass(frozen=True)
class TokenPrices:
    """Dollars per million tokens, and the factor batch requests pay (0.5 = half price)."""

    input: Fraction
    output: Fraction
    cache_write: Fraction
    cache_read: Fraction
    batch_factor: Fraction


@dataclass(frozen=True)
class TokenUsage:
    """Billed tokens for one request, as the API reports them."""

    input_tokens: int
    output_tokens: int
    cache_write_tokens: int
    cache_read_tokens: int


def usage_cost(usage: TokenUsage, prices: TokenPrices) -> Micros:
    """What one batch request cost."""
    total = (
        usage.input_tokens * prices.input
        + usage.output_tokens * prices.output
        + usage.cache_write_tokens * prices.cache_write
        + usage.cache_read_tokens * prices.cache_read
    ) * prices.batch_factor
    return Micros(math.ceil(total))


def worst_case_cost(
    prompt_bytes: int, overhead_tokens: int, max_tokens: int, prices: TokenPrices
) -> Micros:
    """The most one batch request with this prompt can cost."""
    dearest_input = max(prices.input, prices.cache_write)
    total = (
        (prompt_bytes + overhead_tokens) * dearest_input + max_tokens * prices.output
    ) * prices.batch_factor
    return Micros(math.ceil(total))
