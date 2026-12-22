from dataclasses import replace
from datetime import UTC, datetime

import duckdb

from marlowe.links.structural import find_ladder_links
from marlowe.store.links import load_verified_links, save_links
from tests.factories import make_rung

SEEN = datetime(2026, 12, 21, 12, tzinfo=UTC)


def test_saved_verified_links_load_back(connection: duckdb.DuckDBPyConnection) -> None:
    links = list(find_ladder_links([make_rung(y) for y in (40_000, 50_000, 60_000)]))
    assert save_links(connection, links, SEEN) == 3
    assert {link.id: link for link in load_verified_links(connection)} == {
        link.id: link for link in links
    }


def test_rediscovery_updates_verdict_without_duplicating(
    connection: duckdb.DuckDBPyConnection,
) -> None:
    [link] = find_ladder_links([make_rung(50_000), make_rung(60_000)])
    save_links(connection, [link], SEEN)
    save_links(connection, [replace(link, verified=False, evidence="rules changed")], SEEN)
    assert connection.execute("SELECT count(*) FROM links").fetchall() == [(1,)]
    assert load_verified_links(connection) == []
