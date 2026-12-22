from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from marlowe.links.embed import Vectors, embed_markets, market_text
from tests.factories import make_market
from tests.links.fakes import HashingEncoder

LAKERS = make_market(id="kalshi:LAL", question="Lakers win the title", rules_text="If the Lakers.")
CELTICS = make_market(id="kalshi:BOS", question="Celtics win the title", rules_text="If Boston.")


def test_market_text_leads_with_the_question() -> None:
    assert market_text(LAKERS).startswith("Lakers win the title\n")


def test_returns_unit_vectors_in_market_order(tmp_path: Path) -> None:
    embeddings = embed_markets([CELTICS, LAKERS], HashingEncoder(), tmp_path / "e.parquet")
    assert embeddings.market_ids == ["kalshi:BOS", "kalshi:LAL"]
    assert embeddings.vectors.shape == (2, 16)
    assert np.linalg.norm(embeddings.vectors, axis=1) == pytest.approx([1.0, 1.0])


def test_reuses_cached_vectors(tmp_path: Path) -> None:
    cache = tmp_path / "e.parquet"
    first = embed_markets([LAKERS, CELTICS], HashingEncoder(), cache)
    encoder = HashingEncoder()
    second = embed_markets([LAKERS, CELTICS], encoder, cache)
    assert encoder.encoded == []
    assert np.array_equal(first.vectors, second.vectors)


def test_reembeds_a_market_whose_rules_changed(tmp_path: Path) -> None:
    cache = tmp_path / "e.parquet"
    embed_markets([LAKERS, CELTICS], HashingEncoder(), cache)
    edited = replace(LAKERS, rules_text="If the Lakers win the 2027 Finals.")
    encoder = HashingEncoder()
    embed_markets([edited, CELTICS], encoder, cache)
    assert encoder.encoded == [market_text(edited)]


def test_a_different_model_ignores_the_cache(tmp_path: Path) -> None:
    cache = tmp_path / "e.parquet"
    embed_markets([LAKERS], HashingEncoder(), cache)
    other = HashingEncoder()
    other.model_name = "another-model"
    embed_markets([LAKERS], other, cache)
    assert other.encoded == [market_text(LAKERS)]


def test_no_markets_gives_no_vectors(tmp_path: Path) -> None:
    embeddings = embed_markets([], HashingEncoder(), tmp_path / "e.parquet")
    assert embeddings.market_ids == []


class InterruptingEncoder(HashingEncoder):
    """Fails on its second encode call, like a run stopped with Ctrl+C partway through."""

    def encode(self, texts: Sequence[str]) -> Vectors:
        if self.encoded:
            raise KeyboardInterrupt
        return super().encode(texts)


def test_an_interrupted_run_resumes_from_the_last_chunk(tmp_path: Path) -> None:
    cache = tmp_path / "e.parquet"
    markets = [make_market(id=f"kalshi:M{i}", question=f"Market {i}") for i in range(5)]
    with pytest.raises(KeyboardInterrupt):
        embed_markets(markets, InterruptingEncoder(), cache, chunk_size=2)
    encoder = HashingEncoder()
    embeddings = embed_markets(markets, encoder, cache, chunk_size=2)
    assert len(encoder.encoded) == 3  # the first chunk of two was saved before the stop
    assert embeddings.market_ids == [market.id for market in markets]
