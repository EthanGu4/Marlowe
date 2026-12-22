from pathlib import Path

import duckdb
import pytest

from marlowe.store.db import connect


@pytest.fixture
def connection(tmp_path: Path) -> duckdb.DuckDBPyConnection:
    """A fresh, fully migrated database in a temporary folder."""
    return connect(tmp_path / "test.duckdb")
