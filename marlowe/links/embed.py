"""Embed each market's question and rules, so similar markets can be found as neighbours.

Embeddings are cached in one Parquet file keyed by market id, rules hash and model name: a
market is embedded again only when its rules change or the model does, so a daily refresh
costs seconds, not the half hour a full pass over ~125,000 markets takes. That first pass runs
in chunks and saves the cache after each one, so it reports progress and an interrupted run
resumes instead of starting over.

The model sits behind the small ``Encoder`` protocol. Tests use a fake encoder, and PyTorch is
imported only when a real one is built, so the scanner never loads it.
"""

import logging
import os
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import numpy as np
import numpy.typing as npt
import polars as pl

from marlowe.market_data import Market

logger = logging.getLogger(__name__)

CHUNK_SIZE = 5_000  # markets per encode call between cache saves: about a minute on a laptop

Vectors = npt.NDArray[np.float32]


class Encoder(Protocol):
    """Turns texts into unit-length vectors, one row per text."""

    @property
    def model_name(self) -> str: ...

    def encode(self, texts: Sequence[str]) -> Vectors: ...


class SentenceTransformerEncoder:
    """A sentence-transformers model on the CPU, downloaded on first use and cached locally."""

    def __init__(self, model_name: str, batch_size: int) -> None:
        # Windows without Developer Mode cannot symlink the model cache; that only costs disk
        # space, so silence the warning rather than print it on every run.
        os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
        # Imported here, not at module top: it pulls in PyTorch, which takes seconds to load.
        from sentence_transformers import SentenceTransformer

        self._model = SentenceTransformer(model_name, device="cpu")
        self._model_name = model_name
        self._batch_size = batch_size

    @property
    def model_name(self) -> str:
        return self._model_name

    def encode(self, texts: Sequence[str]) -> Vectors:
        vectors = self._model.encode(
            list(texts),
            batch_size=self._batch_size,
            normalize_embeddings=True,  # unit length, so a dot product is the cosine similarity
            convert_to_numpy=True,
            show_progress_bar=False,
        )
        return np.asarray(vectors, dtype=np.float32)


@dataclass(frozen=True)
class MarketEmbeddings:
    """One unit vector per market: row ``i`` of ``vectors`` belongs to ``market_ids[i]``."""

    market_ids: list[str]
    vectors: Vectors


def market_text(market: Market) -> str:
    """What gets embedded: the question first, since the model truncates long rules."""
    return f"{market.question}\n{market.rules_text}"


def _read_cache(path: Path, model_name: str) -> pl.DataFrame:
    if not path.exists():
        return pl.DataFrame()
    return pl.read_parquet(path).filter(pl.col("model") == model_name)


def _write_cache(frame: pl.DataFrame, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + ".partial")
    frame.write_parquet(partial)
    os.replace(partial, path)


def _with_vectors(rows: pl.DataFrame, vectors: Vectors) -> pl.DataFrame:
    dimension = vectors.shape[1]
    return rows.with_columns(pl.Series("vector", vectors, dtype=pl.Array(pl.Float32, dimension)))


def _cache_frame(frame: pl.DataFrame, model_name: str) -> pl.DataFrame:
    return frame.select("market_id", "rules_hash", pl.lit(model_name).alias("model"), "vector")


def embed_markets(
    markets: Sequence[Market], encoder: Encoder, cache_path: Path, chunk_size: int = CHUNK_SIZE
) -> MarketEmbeddings:
    """Embeddings for ``markets`` in the order given, reusing every still-valid cached vector.

    New vectors are computed ``chunk_size`` markets at a time, saving the cache after each
    chunk. At the end the cache is rewritten with exactly these markets, so it never grows past
    the active set.
    """
    cached = _read_cache(cache_path, encoder.model_name)
    wanted = pl.DataFrame(
        {
            "market_id": [market.id for market in markets],
            "rules_hash": [market.rules_hash for market in markets],
            "text": [market_text(market) for market in markets],
        },
        schema={"market_id": pl.String, "rules_hash": pl.String, "text": pl.String},
    )
    if cached.is_empty():
        missing = wanted
        merged = pl.DataFrame()
    else:
        merged = wanted.join(
            cached.select("market_id", "rules_hash", "vector"),
            on=["market_id", "rules_hash"],
            how="inner",
        )
        missing = wanted.join(merged.select("market_id"), on="market_id", how="anti")
    logger.info("Embeddings: %d cached, %d to compute", merged.height, missing.height)

    for start in range(0, missing.height, chunk_size):
        chunk = missing.slice(start, chunk_size)
        fresh = _with_vectors(chunk, encoder.encode(chunk["text"].to_list()))
        merged = fresh if merged.is_empty() else pl.concat([merged, fresh], how="vertical")
        _write_cache(_cache_frame(merged, encoder.model_name), cache_path)  # resume point
        logger.info("Embedded %d of %d markets", start + chunk.height, missing.height)

    if merged.is_empty():
        return MarketEmbeddings([], np.zeros((0, 0), dtype=np.float32))
    ordered = wanted.select("market_id").join(
        merged, on="market_id", how="left", maintain_order="left"
    )
    _write_cache(_cache_frame(ordered, encoder.model_name), cache_path)
    return MarketEmbeddings(
        market_ids=ordered["market_id"].to_list(),
        vectors=ordered["vector"].to_numpy().astype(np.float32, copy=False),
    )
