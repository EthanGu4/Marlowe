from dataclasses import replace
from datetime import UTC, datetime

import duckdb

from marlowe.links.groups import find_exclusive_groups
from marlowe.store.groups import load_verified_groups, save_groups
from tests.links.test_groups import candidate

SEEN = datetime(2026, 12, 23, 12, tzinfo=UTC)


def test_saved_verified_groups_load_back(connection: duckdb.DuckDBPyConnection) -> None:
    [group] = find_exclusive_groups([candidate(n) for n in ("Ann", "Bea", "Cid")])
    assert save_groups(connection, [group], SEEN) == 1
    assert load_verified_groups(connection) == [group]


def test_resaving_updates_the_verdict_without_duplicating(
    connection: duckdb.DuckDBPyConnection,
) -> None:
    [group] = find_exclusive_groups([candidate(n) for n in ("Ann", "Bea", "Cid")])
    save_groups(connection, [group], SEEN)
    save_groups(connection, [replace(group, verified=False, evidence="rules changed")], SEEN)
    assert connection.execute("SELECT count(*) FROM link_groups").fetchall() == [(1,)]
    assert load_verified_groups(connection) == []
