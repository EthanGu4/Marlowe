from fractions import Fraction

from hypothesis import given
from hypothesis import strategies as st

from marlowe.links.llm_cost import TokenPrices, TokenUsage, usage_cost, worst_case_cost

OPUS_BATCH = TokenPrices(
    input=Fraction(4),
    output=Fraction(20),
    cache_write=Fraction(5),
    cache_read=Fraction(1, 5),
    batch_factor=Fraction(1, 2),
)


def test_cost_is_tokens_times_price_at_batch_rates() -> None:
    # 1,000 input at $4/M and 500 output at $20/M: $0.004 + $0.010 = $0.014, halved = $0.007.
    usage = TokenUsage(
        input_tokens=1_000, output_tokens=500, cache_write_tokens=0, cache_read_tokens=0
    )
    assert usage_cost(usage, OPUS_BATCH) == 7_000


def test_cache_tokens_are_priced_separately_and_rounded_up() -> None:
    # 3 cache reads at $0.20/M = 0.6 micro-dollars, halved = 0.3, rounded up to 1.
    usage = TokenUsage(input_tokens=0, output_tokens=0, cache_write_tokens=0, cache_read_tokens=3)
    assert usage_cost(usage, OPUS_BATCH) == 1


@given(
    prompt_bytes=st.integers(0, 50_000),
    overhead=st.integers(0, 5_000),
    max_tokens=st.integers(1, 16_000),
    fraction_read=st.fractions(0, 1),
    fraction_written=st.fractions(0, 1),
    used_output=st.integers(0, 16_000),
)
def test_worst_case_bounds_any_usage_within_the_limits(
    prompt_bytes: int,
    overhead: int,
    max_tokens: int,
    fraction_read: Fraction,
    fraction_written: Fraction,
    used_output: int,
) -> None:
    # However the input splits between plain, cache-write and cache-read tokens, and however
    # much output (up to max_tokens) comes back, the bill never beats the worst case.
    input_bound = prompt_bytes + overhead
    read = int(input_bound * fraction_read)
    written = int((input_bound - read) * fraction_written)
    usage = TokenUsage(
        input_tokens=input_bound - read - written,
        output_tokens=min(used_output, max_tokens),
        cache_write_tokens=written,
        cache_read_tokens=read,
    )
    assert usage_cost(usage, OPUS_BATCH) <= worst_case_cost(
        prompt_bytes, overhead, max_tokens, OPUS_BATCH
    )
