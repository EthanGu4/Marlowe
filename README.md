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

## Development

```
uv run pytest
uv run ruff check . && uv run ruff format .
uv run mypy marlowe
```
