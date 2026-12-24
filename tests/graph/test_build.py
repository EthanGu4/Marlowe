from datetime import UTC, datetime

from marlowe.graph.build import build_graph
from marlowe.links.pair_relation import PairRelation
from marlowe.market_data import Market, Venue
from marlowe.store.labels import Label
from tests.factories import make_market


def nominee(name: str, event_id: str = "NOM") -> Market:
    return make_market(
        id=f"kalshi:{event_id}-{name}",
        event_id=event_id,
        question=f"Nominee: {name}",
        outcome_label=name,
        rules_text=f"If {name} is the nominee, then the market resolves to Yes.",
        exclusive_event=True,
    )


TWIN = make_market(id="polymarket:0xann", venue=Venue.POLYMARKET, event_id="77")
LABEL = Label(
    "kalshi:NOM-Ann",
    "polymarket:0xann",
    "ha",
    "hb",
    PairRelation.EQUIVALENT,
    "human",
    datetime(2026, 12, 24, tzinfo=UTC),
)


def test_the_graph_holds_linked_markets_their_events_and_both_kinds_of_constraint() -> None:
    markets = [nominee("Ann"), nominee("Bea"), nominee("Cid"), TWIN, nominee("Dan", "OTHER")]
    graph = build_graph(markets, [LABEL])
    assert graph.market_ids == {
        "kalshi:NOM-Ann",
        "kalshi:NOM-Bea",
        "kalshi:NOM-Cid",
        "polymarket:0xann",
    }
    shapes = sorted((len(c.terms), c.bound) for c in graph.constraints)
    # The nominee field as one sum, and the equivalence as implies both ways.
    assert shapes == [(2, 0), (2, 0), (3, 1)]


def test_no_labels_means_an_empty_graph() -> None:
    graph = build_graph([nominee("Ann"), nominee("Bea"), nominee("Cid")], [])
    assert graph.market_ids == frozenset()
    assert graph.constraints == []
