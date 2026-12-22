from datetime import UTC, datetime, timedelta

import numpy as np
import pytest

from marlowe.links.candidates import CandidateFilter, CandidatePair, find_candidates
from marlowe.links.embed import MarketEmbeddings
from marlowe.market_data import Market, Venue
from tests.factories import make_market

RULES = CandidateFilter(
    neighbors=3,
    min_similarity=0.5,
    max_close_gap=timedelta(days=30),
    category_groups={"Elections": "Politics"},
)
CLOSE = datetime(2027, 6, 30, tzinfo=UTC)


def _embed(markets: list[Market], vectors: list[list[float]]) -> MarketEmbeddings:
    array = np.array(vectors, dtype=np.float32)
    array /= np.linalg.norm(array, axis=1, keepdims=True)
    return MarketEmbeddings([market.id for market in markets], array)


def test_pairs_similar_markets_from_different_events() -> None:
    kalshi = make_market(id="kalshi:K", event_id="E1")
    poly = make_market(id="polymarket:P", venue=Venue.POLYMARKET, event_id="E2")
    pairs = find_candidates([kalshi, poly], _embed([kalshi, poly], [[1, 0], [1, 0.1]]), RULES)
    assert pairs == [
        CandidatePair("kalshi:K", "polymarket:P", pytest.approx(0.995, abs=1e-3), True)
    ]


def test_skips_markets_in_the_same_event() -> None:
    a = make_market(id="kalshi:A", event_id="E1")
    b = make_market(id="kalshi:B", event_id="E1")
    assert find_candidates([a, b], _embed([a, b], [[1, 0], [1, 0]]), RULES) == []


def test_skips_dissimilar_markets() -> None:
    a = make_market(id="kalshi:A", event_id="E1")
    b = make_market(id="kalshi:B", event_id="E2")
    assert find_candidates([a, b], _embed([a, b], [[1, 0], [0, 1]]), RULES) == []


def test_skips_markets_closing_far_apart() -> None:
    a = make_market(id="kalshi:A", event_id="E1", close_ts=CLOSE)
    b = make_market(id="kalshi:B", event_id="E2", close_ts=CLOSE + timedelta(days=31))
    assert find_candidates([a, b], _embed([a, b], [[1, 0], [1, 0]]), RULES) == []


def test_skips_other_categories_but_groups_elections_with_politics() -> None:
    politics = make_market(id="kalshi:A", event_id="E1", category="Politics")
    elections = make_market(id="kalshi:B", event_id="E2", category="Elections")
    sports = make_market(id="kalshi:C", event_id="E3", category="Sports")
    markets = [politics, elections, sports]
    pairs = find_candidates(markets, _embed(markets, [[1, 0], [1, 0], [1, 0]]), RULES)
    assert [(pair.market_a, pair.market_b) for pair in pairs] == [("kalshi:A", "kalshi:B")]


def test_keeps_only_the_nearest_neighbours() -> None:
    a = make_market(id="kalshi:A", event_id="E1")
    b = make_market(id="kalshi:B", event_id="E2")
    c = make_market(id="kalshi:C", event_id="E3")
    markets = [a, b, c]
    # One neighbour each: A and B pick each other; C is nearer B than A, so it picks B.
    rules = CandidateFilter(1, 0.0, timedelta(days=30), {})
    pairs = find_candidates(markets, _embed(markets, [[1, 0], [1, 0.1], [1, 1]]), rules)
    assert {(pair.market_a, pair.market_b) for pair in pairs} == {
        ("kalshi:A", "kalshi:B"),
        ("kalshi:B", "kalshi:C"),
    }


def test_queue_puts_cross_venue_pairs_first_then_the_most_similar() -> None:
    a = make_market(id="kalshi:A", event_id="E1")
    b = make_market(id="kalshi:B", event_id="E2")
    p = make_market(id="polymarket:P", venue=Venue.POLYMARKET, event_id="E3")
    markets = [a, b, p]
    pairs = find_candidates(markets, _embed(markets, [[1, 0], [1, 0], [1, 0.6]]), RULES)
    assert [pair.cross_venue for pair in pairs] == [True, True, False]
    assert pairs[2] == CandidatePair("kalshi:A", "kalshi:B", pytest.approx(1.0), False)


def test_rejects_embeddings_out_of_order() -> None:
    a = make_market(id="kalshi:A", event_id="E1")
    b = make_market(id="kalshi:B", event_id="E2")
    with pytest.raises(ValueError, match="same order"):
        find_candidates([a, b], _embed([b, a], [[1, 0], [1, 0]]), RULES)
