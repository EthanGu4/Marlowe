# Marlowe

Marlowe scans Kalshi and Polymarket for **logically linked markets**, checks whether their prices
break the rule the link implies, and measures which mispricings could really have been traded
after fees.

Example: "Team X wins the title" implies "Team X reaches the final", so P(title) <= P(final).
If title Yes asks 30c and final Yes asks 25c, buying final Yes (25c) + title No (70c) costs 95c
and pays at least $1 in every outcome.

The goal is a measured study, not profit: how much linked mispricing exists, how much survives
fees and real size, how long it lasts, and why. Marlowe only reads public data and simulates
trades; it never places orders.

## Setup

Requires [uv](https://docs.astral.sh/uv/).

```
uv sync
cp .env.example .env   # optional: override defaults
```

## Running the scanner

```
uv run marlowe scan          # snapshot every venue every 5 minutes, until stopped
uv run marlowe scan --once   # a single scan
```

Each scan stores markets and their resolution rules in `data/marlowe.duckdb` and writes
top-of-book prices with sizes to `data/snapshots/date=YYYY-MM-DD/HHMMSS-<venue>.parquet`.
Prices are integer micro-dollars and sizes integer micro-shares. To query the snapshots:

```python
import duckdb
from pathlib import Path
from marlowe.store.parquet import create_snapshots_view

connection = duckdb.connect()
create_snapshots_view(connection, Path("data/snapshots"))
connection.sql("SELECT * FROM snapshots LIMIT 5").show()
```

Settings (scan interval, categories, rate limits) are in `marlowe/config.py` and can be
overridden with `MARLOWE_*` environment variables or a `.env` file. Design choices and
their evidence are recorded in [docs/decisions.md](docs/decisions.md).

## Development

```
uv run pytest
uv run ruff check . && uv run ruff format .
uv run mypy marlowe
```
