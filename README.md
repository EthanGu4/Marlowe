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

After each scan, `marlowe scan` also finds structural links (threshold ladders and mutually
exclusive events), verifies them against the markets' written terms, and records every linked
pair priced under $1 in the `violations` table. Exclusive events of three or more markets are
also checked as a whole (`link_groups`): a linear program finds the cheapest bundle of the
group's asks that pays $1 whatever happens, which catches mispricings no single pair shows.
Group violations go in the same table with `subject = 'group'`. To run those checks on their
own, and backfill any scans not yet checked, stop the scanner and run:

```
uv run marlowe check
```

Hand-labeled links are checked too: `marlowe label` and `marlowe relabel` write the pairs a
person judged linked to `data/labeled_links.parquet`, and the scanner prices them each cycle
(`subject = 'labeled_link'`), re-checking every scan on disk whenever the labels change.

**The paper desk** then trades every episode that cleared the 1c buffer at real size: it
enters one scan later, at that scan's asks, or records the chance as gone if the gap closed;
holds every leg to resolution; and checks each payout against its guarantee (`paper_trades`).

## The dashboard

```
uv run streamlit run marlowe/app/main.py
```

Opens at http://localhost:8765 (local only). Four tabs: the funnel from apparent mispricing to
trades actually entered, the paper desk's bets and their locked-in return per year against
cash, each mispricing with its bundle cost and both venues' prices over time, and a search
over every market's price history. It reads only Parquet files the scanner rewrites after
each round of checks (`data/reports/`), so it runs alongside the scanner.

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

## Finding links with the LLM

These research commands read the markets export the scanner writes after every scan
(`data/markets.parquet`) and keep their own database (`data/research.duckdb`), so they run
while `marlowe scan` keeps going.

```
uv run marlowe candidates    # embed markets, build the queue of similar cross-event pairs
uv run marlowe label         # hand-label pairs in the terminal (the answer key); q to stop
uv run marlowe relabel TEXT  # show labeled pairs mentioning TEXT again, to fix a slip
uv run marlowe llm-label     # ask Claude to judge pairs from the front of the queue
uv run marlowe nli-label     # free baseline: judge the labeled pairs with a local NLI model
uv run marlowe report        # finder precision and recall against the hand labels
uv run marlowe report --finder nli   # the same for the NLI baseline
```

`candidates` embeds every active market with a small local model the first time (about half
an hour on a laptop CPU) and only new or changed markets after that. `llm-label` uses the
Message Batches API and costs real money: it stops before total recorded spend could pass
`MARLOWE_LLM_BUDGET_DOLLARS` ($10 by default). It needs Claude API credentials: sign in with
`ant auth login`, or put `ANTHROPIC_API_KEY=...` in `.env` (git-ignored). Set a matching spend
limit in the Claude Console as a backstop.

LLM answers are judgements, not links yet: none reaches the price checks or the paper desk
until it has been verified.

## Development

```
uv run pytest
uv run ruff check . && uv run ruff format .
uv run mypy marlowe
```
