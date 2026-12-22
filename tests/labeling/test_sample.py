from marlowe.labeling.sample import label_queue
from marlowe.links.candidates import CandidatePair

QUEUE = [CandidatePair(f"kalshi:A{i:02}", f"kalshi:B{i:02}", 0.9, False) for i in range(20)]


def _keys(pairs: list[CandidatePair]) -> list[tuple[str, str]]:
    return [(pair.market_a, pair.market_b) for pair in pairs]


def test_samples_only_from_the_front_of_the_queue() -> None:
    queue = label_queue(QUEUE, set(), pool_size=10, target=10, seed=1)
    assert sorted(_keys(queue)) == _keys(QUEUE[:10])


def test_same_seed_gives_the_same_order() -> None:
    first = label_queue(QUEUE, set(), pool_size=20, target=5, seed=3)
    assert first == label_queue(QUEUE, set(), pool_size=20, target=5, seed=3)
    assert first != QUEUE[:5]  # shuffled, not simply the top of the queue


def test_resuming_skips_labeled_pairs_and_stops_at_the_target() -> None:
    first = label_queue(QUEUE, set(), pool_size=20, target=5, seed=3)
    done = set(_keys(first[:2]))
    resumed = label_queue(QUEUE, done, pool_size=20, target=5, seed=3)
    assert resumed == first[2:5]


def test_nothing_left_once_the_target_is_reached() -> None:
    done = set(_keys(QUEUE[:20]))
    assert label_queue(QUEUE, done, pool_size=20, target=5, seed=3) == []
