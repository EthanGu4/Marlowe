from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest

from marlowe.pipeline import StructuralLinks
from marlowe.store.db import connect
from marlowe.store.markets import upsert_markets
from tests.factories import make_rung

SEEN = datetime(2026, 12, 21, tzinfo=UTC)


def test_refresh_rederives_only_changed_events(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    connection = connect(tmp_path / "db.duckdb")
    rungs = [make_rung(yards) for yards in (40_000, 50_000, 60_000)]
    upsert_markets(connection, rungs, SEEN)
    links = StructuralLinks()

    assert len(links.refresh(connection)) == 3
    with caplog.at_level("INFO", logger="marlowe.pipeline"):
        assert len(links.refresh(connection)) == 3
    assert "0 re-derived" in caplog.text

    # A rules change in the event re-derives its links, and breaks the template here.
    upsert_markets(connection, [replace(rungs[0], rules_text="Different rules.")], SEEN)
    assert len(links.refresh(connection)) == 1  # only 60k -> 50k still verifies
