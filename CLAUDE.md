## What this project is

**Marlowe** (package `marlowe`) scans Kalshi and Polymarket for **logically linked markets**, checks whether their prices break the rule the link implies, and measures which mispricings could really have been traded after fees. Named after Philip Marlowe, the detective who connects clues nobody else links up.

Example: "Team X wins the title" implies "Team X reaches the final", so P(title) <= P(final). If title Yes is 30c and final Yes is 25c, buying final Yes (25c) + title No (70c) costs 95c and pays at least $1 in every outcome.

The goal is a **measured study**, not profit: how much linked mispricing exists, how much survives fees and real size, how long it lasts, and why. It is a portfolio project for ML and quant recruiting, so correctness, honest evaluation and readable code matter more than features.

**Where the edge is:** not speed. Bots own same-market sums, identical cross-venue questions and big markets. Marlowe targets thin markets, slow long-dated markets, links that need reading the rules, groups of 3+ markets (LP), thin markets lagging after news, and new listings.

## Hard rules

1. **No real trading.** Read public data and simulate trades only. No order placement or account credentials unless I explicitly ask.
2. **No secrets in the repo.** Keys come from `.env` (git-ignored); never log them.
3. **Respect rate limits:** backoff with jitter, caching, batch endpoints.
4. **Executable prices only:** asks for buys, plus the size available. Never last trade or midpoint.
5. **Fees on every leg,** all in `checks/fees.py` with source URL and date checked. Kalshi general taker fee: `ceil_to_cent(0.07 * C * P * (1 - P))`. Polymarket fees vary by market and venue.
6. **A link is real only if the resolution rules agree.** Unverified links never reach the paper desk.
7. **No lookahead.** The paper desk enters one snapshot after detection, at the prices then.
8. **UTC everywhere;** money in integer micro-dollars and sizes in integer micro-shares (`money.py`), rounded exactly as the venue does. Both venues quote below a cent; see `docs/decisions.md`.

## Code quality

Write clean, readable code someone can understand on first read; a recruiter will look at this repo.

- **Structure:** one clear responsibility per module and per file. Group by feature (`ingest/`, `links/`, `checks/`...), not by type. No `utils.py` dumping grounds; if a helper is shared, give it a named module. Keep files under ~300 lines; split when they grow.
- **Functions:** small, single-purpose, descriptive names (`compute_net_edge`, not `calc2`). Prefer pure functions for all pricing math; keep I/O (APIs, database) at the edges.
- **Types:** type hints everywhere; Pydantic models or dataclasses for data passed between modules, not loose dicts.
- **Naming:** full words, domain terms used consistently (`market`, `link`, `violation`, `edge`, `leg`).
- **Comments:** docstrings on public functions saying what and why; comment the reasoning behind math, not obvious lines.
- **Config:** settings (intervals, buffers, categories) in one `config.py` loaded from env, never magic numbers scattered around.
- **Errors and logs:** handle API and parse failures explicitly; use `logging`, not `print`.
- **No dead code,** commented-out blocks or unused imports. Run ruff and mypy before calling anything done.

## Tech stack

Python 3.12 with `uv` · `httpx` (async) · DuckDB + Parquet · Polars + matplotlib · `sentence-transformers` · LLM API with Pydantic-validated JSON output · numpy + `scipy.optimize.linprog` · Streamlit dashboard · Typer CLI · pytest + hypothesis · ruff · mypy. Runs 24/7 on a small VPS. Justify any new dependency.

## Repository layout

```
marlowe/
  config.py
  cli.py         # marlowe scan | label | check | report
  ingest/        # kalshi.py, polymarket.py, snapshot.py
  store/         # schema.sql, db.py, parquet.py
  links/         # structural.py, embed.py, candidates.py, llm_label.py, verify.py
  checks/        # fees.py, pairs.py, lp_groups.py, violations.py
  desk/          # paper trades, settlement, returns
  evaluate/      # funnel, lifetimes, finder precision, charts
  ml/            # extensions: NLI classifier, persistence model
  app/           # streamlit dashboard
tests/           # mirrors marlowe/ (tests/checks/test_pairs.py, ...)
data/            # local DB + parquet (git-ignored)
notebooks/       # exploration only, never imported
docs/            # writeup, decisions, charts
```

## Commands

```
uv sync
uv run pytest
uv run ruff check . && uv run ruff format .
uv run mypy marlowe
uv run marlowe scan | label | check | report
uv run streamlit run marlowe/app/main.py
```

## Data model (DuckDB)

- `markets`: id, venue, event, question, rules_text, rules_hash, category, close_ts, result
- `snapshots`: market_id, ts, yes/no bid and ask, ask sizes, volume (Parquet by date)
- `links`: market_a, market_b, relation (`implies`, `excludes`, `equivalent`, `complete_set`, `ladder`), source (`structural`, `llm`, `model`, `human`), confidence, evidence, verified
- `link_groups`: market_ids, outcome matrix (for LP checks)
- `llm_cache`: pair key + both rules hashes + model -> response
- `violations`: link or group, first/last seen, max gross and net edge, tradable size
- `paper_trades`: legs, cost, fees, guaranteed min payout, settled payout
- `labels`: hand labels, the answer key for the link finder

Schema changes go through `store/schema.sql` and a migration function.

## Pipeline

1. **Ingest** every 5 min: markets, rules, best bid/ask with sizes. Start with 1 to 2 categories.
2. **Structural links:** same event, threshold and date ladders, complete sets. Build first.
3. **Candidates:** embed question + rules; nearest neighbors filtered by close date and category.
4. **LLM labeling:** both questions and full rules in; relation, direction, confidence and quoted evidence out. Cached.
5. **Verification:** adversarial second prompt, date and source checks, human review before the paper desk.
6. **Checks:** pairs in closed form (A implies B: `1 - ask_B_yes - ask_A_no - fees`); groups via LP `min c^T x s.t. A x >= 1, x >= 0`. Flag only above a 1c buffer and a minimum size.
7. **Paper desk:** enter one snapshot late, hold to resolution, assert payout >= guaranteed minimum (if not, a link was wrong). Report return per day of locked capital.
8. **Evaluation:** finder precision/recall; the funnel (all -> after fees -> with size -> still open); lifetimes; capturable dollars per week.

## Testing priorities

- Property tests: every flagged bundle pays >= $1 in every outcome; fees match the venue's worked examples.
- LP: hand-computed small cases; consistent prices are never flagged.
- Paper desk: no-lookahead test.
- LLM calls mocked; recorded API fixtures, no live network in tests.

## ML extensions (after the core works)

1. Link classifier as NLI: fine-tune a small model (e.g. DeBERTa-v3); compare zero-shot vs. LLM vs. fine-tuned on precision, recall, cost and speed. Split by event.
2. Release the labeled pairs as a Hugging Face dataset.
3. Persistence model: will a violation stay open N minutes? Time-based split.

## Roadmap

Week 1 pipeline running 24/7 · Week 2 structural links + pair checks · Week 3 LLM link finder + 200 hand labels · Weeks 4 to 5 LP, paper desk, evaluation, dashboard, writeup · Then ML extensions.

## How to work with me

- I want to **understand** the code. For pricing math, the LP and the paper desk, explain the reasoning alongside the code.
- Small, reviewable changes; run tests, ruff and mypy before saying it's done.
- If unsure about a link, fee or API behavior, say so and cite the source.
- If a result looks too good, suspect a bug first.
- Record decisions and findings in `docs/` as we go.