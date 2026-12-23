"""Writing a query's result to Parquet so other processes can read it while the scanner runs.

DuckDB lets one process hold a database file, so the research commands and the dashboard read
exports instead. Each export is written beside its target and swapped in, so a reader never
sees half a file. On Windows the swap fails while a reader has the old file open; that export
is skipped with a warning and the next cycle writes a fresh one.
"""

import logging
import os
from pathlib import Path

import duckdb

logger = logging.getLogger(__name__)


def sql_text(value: str) -> str:
    """A SQL string literal; DuckDB cannot bind parameters inside COPY or a view's file path."""
    return "'" + value.replace("'", "''") + "'"


def swap_into_place(partial: Path, path: Path) -> bool:
    """Move a finished file over its target; False, and the old file kept, if it is in use."""
    try:
        os.replace(partial, path)
    except PermissionError:
        logger.warning("Export %s is in use; keeping the previous one", path)
        partial.unlink(missing_ok=True)
        return False
    return True


def export_query(connection: duckdb.DuckDBPyConnection, query: str, path: Path) -> bool:
    """Write ``query``'s rows to ``path`` as Parquet; return whether the file was replaced."""
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + ".partial")
    connection.execute(f"COPY ({query}) TO {sql_text(str(partial))} (FORMAT parquet)")
    return swap_into_place(partial, path)
