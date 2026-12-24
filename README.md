# Marlowe

Marlowe builds a **market graph** across Kalshi and Polymarket. Every market is a node, and
every logical link between two markets is an edge: one implies the other, they exclude each
other, or they are the same question on two venues. Each link is checked against both markets'
written resolution rules before it counts.

Example: "Team X wins the title" implies "Team X reaches the final", so P(title) <= P(final).
If title Yes asks 30c and final Yes asks 25c, buying final Yes (25c) + title No (70c) costs 95c
and pays at least $1 in every outcome.

The graph is used to answer three questions, each with a measured, out-of-sample result:

1. **Can a free model find the links?** A small cross-encoder is trained on links the venues
   define themselves and scored on hand-labeled cross-venue pairs.
2. **Does combining linked markets give better prices?** A coherence engine finds the nearest
   logically consistent set of probabilities to the live prices, giving each market a fair
   price. Does it predict settlement better than the market's own price?
3. **How does information spread between venues?** On verified twins, which venue leads
   price discovery, by how much, and is the lag tradable after fees?

Marlowe only reads public data and simulates trades; it never places orders. Every model is
free and runs locally.

## Results so far

- **Links inside one venue are efficient.** Ladders and exclusive events showed small gaps,
  but fees absorbed every one.
- **Cross-venue twins disagree by more than fees.** 243 hand-verified links produced 20
  flagged episodes; the paper desk entered 8, worth $8.58 guaranteed on $546 of capital. All
  resolve in 2027–28, so they return 0.5–2.1% a year, below cash.
- **Labels decide everything.** The first run's three biggest "edges" were mislabeled pairs.
- **A zero-shot NLI model cannot find links:** 28% precision, 10% recall against the hand
  labels. That is the baseline the trained classifier has to beat.

Details and evidence are in [docs/decisions.md](docs/decisions.md).

## Setup

Requires [uv](https://docs.astral.sh/uv/).

```
uv sync
cp .env.example .env   # optional: override defaults
```

## Collecting data

```
uv run marlowe scan          # broad scan: every market, every 5 minutes, until stopped
uv run marlowe scan --once   # a single scan
uv run marlowe focus         # focused scan: only linked markets, every 30 seconds
```

**The broad scan** stores markets and their rules in `data/marlowe.duckdb` and top-of-book
prices with sizes in `data/snapshots/date=YYYY-MM-DD/HHMMSS-<venue>.parquet`. After each scan
it:

- builds structural links (threshold ladders, exclusive events) and verifies them against the
  rules;
- prices every verified link and every exclusive group of 3+ markets (a linear program finds
  the cheapest bundle that pays $1 whatever happens), recording mispricings in `violations`;
- runs **the paper desk**: every episode that cleared the 1c buffer at real size is entered
  one scan later at that scan's asks, held to resolution, and settled against the venues'
  real results, with each payout checked against its guarantee (`paper_trades`).
- runs **the coherence engine** on the market graph (the focus list's markets, their
  structural links and groups, and the hand-labeled links): every market gets a fair price,
  the probability nearest its quote that obeys every link, and every connected group of
  markets an incoherence score. Written to `data/fair/date=YYYY-MM-DD/HHMMSS-fair.parquet`.

**The focused scan** polls the markets in verified cross-venue links, plus the other markets
of their events (about 1,600), often enough to measure which venue moves first. It writes
`data/focus/date=YYYY-MM-DD/` and never opens the database, so it runs alongside the broad
scan.

To rerun the checks on their own and backfill any scans not yet checked, stop the broad scan
and run `uv run marlowe check`.
Each broad scan prices its newest unpriced scans; `uv run marlowe coherence` prices every
stored scan at once and runs beside the scanners (it reads only the exports).

## Settled history

```
uv run marlowe history            # settled Kalshi markets with hourly quotes (resumable)
uv run marlowe history --limit 50 # stop after 50 series
```

To score fair prices against real outcomes, `marlowe history` downloads markets that have
already settled from Kalshi's public history: for every live series in the tracked categories,
its recent events with two or more settled markets, each market's result, and its hourly bid
and ask before the close. One file per series under `data/history/`; a series already there
is skipped, so the download can be stopped and restarted. It runs beside both scanners on its
own small request budget and never opens the database.

## Finding links

These commands read the markets export the scanner writes (`data/markets.parquet`) and keep
their own database (`data/research.duckdb`), so they run while the scanners keep going.

```
uv run marlowe candidates    # embed markets, queue similar pairs from different events
uv run marlowe label         # hand-label pairs in the terminal (the answer key); q to stop
uv run marlowe relabel TEXT  # show labeled pairs mentioning TEXT again, to fix a slip
uv run marlowe nli-label     # zero-shot baseline: judge the labeled pairs with a local model
uv run marlowe report        # a finder's precision and recall against the hand labels
```

Pairs labeled as linked are written to `data/labeled_links.parquet`; the broad scan prices
them every cycle and rechecks its history whenever the labels change.

## The dashboard

```
uv run streamlit run marlowe/app/main.py
```

Opens at http://localhost:8765 (local only). Tabs: the funnel from apparent mispricing to
trades entered, the paper desk against cash, each mispricing's bundle cost and both venues'
prices over time, and a search over every market's price history. It reads only files the
scanner rewrites after each round of checks, so it runs alongside the scanner.

## Querying the data

Prices are integer micro-dollars and sizes integer micro-shares.

```python
import duckdb
from pathlib import Path
from marlowe.store.parquet import create_snapshots_view

connection = duckdb.connect()
create_snapshots_view(connection, Path("data/snapshots"))
connection.sql("SELECT * FROM snapshots LIMIT 5").show()
```

Settings (intervals, categories, rate limits, models) are in `marlowe/config.py` and can be
overridden with `MARLOWE_*` environment variables or a `.env` file.

## Roadmap

1. Focused scanner.
2. Coherence engine: fair prices and incoherence for every market in the graph.
3. Settled-history dataset, then Brier-score tests of fair prices against market prices.
4. Link classifier fine-tuned on venue-defined links, scored on the hand labels.
5. Price discovery and lead–lag between venues on the focused data.
6. A temporal graph model of how price moves spread through the graph.
7. Strategy tests on the paper desk, dashboard views and a writeup.

## Development

```
uv run pytest
uv run ruff check . && uv run ruff format .
uv run mypy marlowe
```
