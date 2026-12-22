"""Candidate pairs for the link finder: markets that read alike but sit in different events.

Structural links already cover markets inside one event. The links worth an LLM's time are the
ones the venues never spell out: the same question listed on both venues, or "wins the title"
in one event and "reaches the final" in another. Those pairs read alike, so each market's
nearest neighbours by embedding are a cheap, high-recall shortlist.

Search is exact (no approximate index): within a category group, similarities are computed a
block of rows at a time as a matrix product of unit vectors, pairs that fail a filter are masked
out, and the top neighbours per row are kept. About 125,000 markets take a few minutes on a laptop.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import timedelta

import numpy as np
import numpy.typing as npt

from marlowe.links.embed import MarketEmbeddings, Vectors
from marlowe.market_data import Market

BLOCK_ROWS = 512  # rows per similarity block: 512 x 100k float32 is about 200 MB


@dataclass(frozen=True)
class CandidateFilter:
    """Which neighbours count as candidates."""

    neighbors: int
    min_similarity: float
    max_close_gap: timedelta
    category_groups: Mapping[str, str]

    def group_of(self, market: Market) -> str:
        return self.category_groups.get(market.category, market.category)


@dataclass(frozen=True)
class CandidatePair:
    """Two markets worth judging, stored with ``market_a < market_b``."""

    market_a: str
    market_b: str
    similarity: float
    cross_venue: bool


def _neighbours_in_group(
    vectors: Vectors,
    events: npt.NDArray[np.int64],
    closes: npt.NDArray[np.int64],
    rules: CandidateFilter,
) -> list[tuple[int, int, float]]:
    """(row, neighbour, similarity) for each row's best neighbours that pass every filter."""
    count = len(vectors)
    keep = min(rules.neighbors, count - 1)
    if keep <= 0:
        return []
    gap_seconds = rules.max_close_gap.total_seconds()
    found: list[tuple[int, int, float]] = []
    for start in range(0, count, BLOCK_ROWS):
        stop = min(start + BLOCK_ROWS, count)
        similarity = vectors[start:stop] @ vectors.T
        blocked = (
            (events[start:stop, None] == events[None, :])  # same event, including itself
            | (np.abs(closes[start:stop, None] - closes[None, :]) > gap_seconds)
            | (similarity < rules.min_similarity)
        )
        similarity[blocked] = -np.inf
        best = np.argpartition(-similarity, keep - 1, axis=1)[:, :keep]
        for offset, neighbours in enumerate(best):
            row = start + offset
            for neighbour in neighbours:
                score = float(similarity[offset, neighbour])
                if score != -np.inf:
                    found.append((row, int(neighbour), score))
    return found


def find_candidates(
    markets: Sequence[Market], embeddings: MarketEmbeddings, rules: CandidateFilter
) -> list[CandidatePair]:
    """Candidate pairs in queue order: cross-venue first, then most similar first.

    ``embeddings`` must hold one row per market, in the same order.
    """
    if embeddings.market_ids != [market.id for market in markets]:
        raise ValueError("embeddings must be in the same order as markets")
    by_group: dict[str, list[int]] = {}
    for index, market in enumerate(markets):
        by_group.setdefault(rules.group_of(market), []).append(index)

    event_codes = {event: code for code, event in enumerate({m.event_id for m in markets})}
    best: dict[tuple[str, str], float] = {}
    for indices in by_group.values():
        group = [markets[index] for index in indices]
        vectors = embeddings.vectors[indices]
        events = np.array([event_codes[market.event_id] for market in group], dtype=np.int64)
        closes = np.array([int(market.close_ts.timestamp()) for market in group], dtype=np.int64)
        for row, neighbour, score in _neighbours_in_group(vectors, events, closes, rules):
            pair = tuple(sorted((group[row].id, group[neighbour].id)))
            key = (pair[0], pair[1])
            best[key] = max(score, best.get(key, -np.inf))

    venue_of = {market.id: market.venue for market in markets}
    pairs = [
        CandidatePair(a, b, score, cross_venue=venue_of[a] != venue_of[b])
        for (a, b), score in best.items()
    ]
    pairs.sort(
        key=lambda pair: (not pair.cross_venue, -pair.similarity, pair.market_a, pair.market_b)
    )
    return pairs
