"""Building the market graph: which markets it holds and which constraints tie them.

The graph covers the markets the focused scan watches: those in hand-verified cross-venue
links, plus the rest of their events. Its constraints are the hand-labeled links themselves
and the structural links and exclusive groups the venues define inside those events. Both
come from the scanner's exports, so the graph can be built without opening the database.
"""

from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from marlowe.graph.constraints import Constraint, graph_constraints
from marlowe.ingest.focus import focus_market_ids
from marlowe.links.groups import find_exclusive_groups
from marlowe.links.labeled import links_from_labels
from marlowe.links.structural import find_structural_links
from marlowe.market_data import Market
from marlowe.store.labels import Label


@dataclass(frozen=True)
class MarketGraph:
    market_ids: frozenset[str]
    constraints: list[Constraint]


def build_graph(markets: Sequence[Market], labels: Iterable[Label]) -> MarketGraph:
    """The graph over the linked markets and their events, from open markets and hand labels."""
    labels = list(labels)
    events = {market.id: f"{market.venue}:{market.event_id}" for market in markets}
    members = frozenset(focus_market_ids(labels, events))
    by_event: dict[tuple[str, str], list[Market]] = defaultdict(list)
    for market in markets:
        if market.id in members:
            by_event[(market.venue, market.event_id)].append(market)
    links = [link for event in by_event.values() for link in find_structural_links(event)]
    groups = [group for event in by_event.values() for group in find_exclusive_groups(event)]
    return MarketGraph(members, graph_constraints([*links, *links_from_labels(labels)], groups))
