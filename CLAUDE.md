## What this project is

**Marlowe** (package `marlowe`) builds a **market graph** across Kalshi and Polymarket. Markets are the nodes. Logical links between them are the edges: `implies`, `excludes`, `equivalent`, each verified against both markets' resolution rules. Marlowe then uses the graph to answer three questions, each with a measured, out-of-sample result. Named after Philip Marlowe, the detective who connects clues nobody else links up.

1. **Can a free model find the links?** A small cross-encoder is fine-tuned on links the venues define themselves (weak supervision) and scored on hand-labeled cross-venue pairs, against a zero-shot baseline.
2. **Does combining linked markets give better prices?** The **coherence engine** projects all live prices onto the nearest logically consistent set of probabilities. That gives a fair price and an incoherence score for every market. Test: does the fair price beat the market's own price at predicting settlement (Brier score) and the next move?
3. **How does information spread between venues?** On hand-verified twins, which venue leads price discovery, by how many minutes, and is the lag tradable after fees?

Example link: "Team X wins the title" implies "Team X reaches the final", so P(title) <= P(final). If title Yes is 30c and final Yes is 25c, buying final Yes (25c) + title No (70c) costs 95c and pays at least $1 in every outcome.

It is a portfolio project for ML and quant recruiting, so correctness, honest evaluation and readable code matter more than features. A result of "no tradable edge" is fine if it is measured properly.

**Findings so far (`docs/decisions.md`):** links inside one venue are priced efficiently, with fees absorbing every gap. Cross-venue twins do disagree by more than fees, but the gaps found so far are long-dated (2027–28), so they return less than cash. Mislabeled pairs produced the biggest fake edges.

## Hard rules

1. **No real trading.** Read public data and simulate trades only. No order placement or account credentials unless I explicitly ask.
2. **Free software only.** Open-weights models run locally; no paid APIs unless I explicitly ask. No secrets in the repo; anything private comes from `.env` (git-ignored) and is never logged.
3. **Respect rate limits:** backoff with jitter, caching, batch endpoints. The broad and focused scanners share each venue's budget.
4. **Executable prices only:** asks for buys, plus the size available. Never last trade or midpoint for trading decisions. Models may use midpoints as features, but never as entry prices.
5. **Fees on every leg,** all in `checks/fees.py` with source URL and date checked. Kalshi taker fee: `0.07 * C * P * (1 - P)` rounded up to $0.000001. Polymarket fees vary by market.
6. **A link is real only if the resolution rules agree.** Only verified links enter the graph that prices are projected onto, and only those reach the paper desk.
7. **No lookahead.** The paper desk enters one snapshot after detection, at the prices then. Models train only on data from before the period they are tested on.
8. **Honest evaluation:** split by time (walk-forward) and by event; group error ranges by event; correct for testing many pairs at once; report the baseline beside every model.
9. **UTC everywhere;** money in integer micro-dollars and sizes in integer micro-shares (`money.py`), rounded exactly as the venue does. Both venues quote below a cent; see `docs/decisions.md`.

## Code quality

Write clean, readable code someone can understand on first read; a recruiter will look at this repo.

- **Structure:** one clear responsibility per module and per file. Group by feature (`ingest/`, `links/`, `graph/`...), not by type. No `utils.py` dumping grounds; if a helper is shared, give it a named module. Keep files under ~300 lines; split when they grow.
- **Functions:** small, single-purpose, descriptive names (`compute_net_edge`, not `calc2`). Prefer pure functions for pricing math and models; keep I/O (APIs, database) at the edges.
- **Types:** type hints everywhere; Pydantic models or dataclasses for data passed between modules, not loose dicts.
- **Naming:** full words, domain terms used consistently (`market`, `link`, `graph`, `violation`, `edge`, `leg`, `fair price`).
- **Comments:** docstrings on public functions saying what and why; comment the reasoning behind math, not obvious lines.
- **Config:** settings (intervals, buffers, categories, model names) in one `config.py` loaded from env, never magic numbers scattered around.
- **Errors and logs:** handle API and parse failures explicitly; use `logging`, not `print`.
- **No dead code,** commented-out blocks or unused imports. Run ruff and mypy before calling anything done.

## Tech stack

Python 3.12 with `uv` · `httpx` (async) · DuckDB + Parquet · Polars · Altair + Streamlit dashboard · `sentence-transformers` (embeddings, cross-encoders, fine-tuning on CPU via PyTorch) · numpy + scipy (`linprog` for bundles) · cvxpy with Clarabel (the coherence engine's convex solve) · Typer CLI · pytest + hypothesis · ruff · mypy. Runs locally on a laptop (no NVIDIA GPU: models must train on CPU). Justify any new dependency.

## Repository layout

```
marlowe/
  config.py, money.py, clock.py, market_data.py, pipeline.py
  cli/           # scanner.py (scan, focus, check), research.py (candidates, label, relabel, report), local_model.py
  ingest/        # kalshi.py, polymarket.py, snapshot.py, focus.py, results.py, kalshi_history.py, http_client.py
  store/         # schema.sql, research.sql, db.py, parquet.py, one module per table
  links/         # structural.py, verify.py, groups.py, labeled.py, embed.py, candidates.py
  labeling/      # the terminal labeler and relabeler
  checks/        # fees.py, pairs.py, lp_groups.py, violations.py
  graph/         # constraints.py, prices.py, coherence.py, build.py, history.py (the market graph and coherence engine)
  ml/            # nli.py (zero-shot baseline); fine-tuned classifier, temporal model (planned)
  desk/          # paper trades, settlement, returns
  evaluate/      # funnel, finder precision, model scoring
  app/           # streamlit dashboard
tests/           # mirrors marlowe/ (tests/checks/test_pairs.py, ...)
data/            # local DBs + parquet (git-ignored)
docs/            # decisions, writeup, charts
```

## Commands

```
uv sync
uv run pytest
uv run ruff check . && uv run ruff format .
uv run mypy marlowe
uv run marlowe scan            # broad scan: every market, every 5 min, then checks + paper desk
uv run marlowe focus           # focused scan: linked markets only, every 30 s
uv run marlowe coherence       # fair prices for every stored scan (the broad scan also prices new ones)
uv run marlowe history         # settled-history dataset: settled Kalshi markets with hourly quotes
uv run marlowe candidates | label | relabel TEXT | nli-label | report
uv run streamlit run marlowe/app/main.py
```

The scanner runs from a separate worktree, `../Marlowe-scanner`, kept on `main`. Never run live scans from the development folder alongside it, and never open its database while it runs (DuckDB allows one writer): copy the data to a scratch folder to analyse it.

## Data model

- `markets`: id, venue, event, question, rules_text, rules_hash, category, close_ts, result
- `snapshots`: market_id, ts, yes/no bid and ask with sizes (Parquet by date, broad scan)
- `focus_snapshots`: the same, every 30 s for linked markets and their events (Parquet by date)
- `links`: market_a, market_b, relation, source (`structural`, `human`, `model`), confidence, evidence, verified
- `link_groups`: exclusive events of 3+ markets (for LP checks)
- `violations`, `paper_trades`: mispricing episodes and the desk's simulated trades
- `history/`: settled markets and their hourly bid and ask before close, one Parquet file per series (Kalshi)
- `fair/`: the coherence engine's fair price and incoherence for every scan (Parquet by date)
- research DB: `candidates`, `labels` (the answer key), `model_judgements`

Schema changes go through `store/schema.sql` (or `research.sql`) and a migration function.

## Pipeline

1. **Broad scan** every 5 min: markets, rules, best bid/ask with sizes (Sports, Politics/Elections).
2. **Focused scan** every 30 s: markets in verified cross-venue links and the rest of their events, for price discovery and the coherence engine.
3. **Links:** structural links from venue structure; candidates from embeddings; hand labels and model judgements decide cross-venue links.
4. **Checks:** pairs in closed form (A implies B: `1 - ask_B_yes - ask_A_no - fees`); groups via LP `min c^T x s.t. A x >= 1, x >= 0`. Flag only above a 1c buffer and a minimum size.
5. **Coherence engine:** project prices onto the consistent set defined by the graph; store fair prices and incoherence.
6. **Paper desk:** enter one snapshot late, hold to resolution, settle against real results, assert payout >= guaranteed minimum (if not, a link was wrong).
7. **Evaluation:** finder precision/recall; Brier scores of fair vs. market price; lead-lag and information share; funnel and return on locked capital.

## Testing priorities

- Property tests: every flagged bundle pays >= $1 in every outcome; fees match the venue's worked examples; projected prices satisfy every link.
- LP and projection: hand-computed small cases; consistent prices are left unchanged.
- Paper desk and models: no-lookahead tests.
- Recorded API fixtures; no live network and no model downloads in tests (fake models).

## Roadmap

**Core**
1. Focused scanner.
2. Coherence engine on today's graph.
3. Settled-history dataset (price history and results of resolved markets).
4. Coherence evaluation (Brier, next-move prediction).
5. Weak-supervision link classifier vs. the zero-shot baseline.
6. Price discovery and lead-lag on 2–4 weeks of focused data.
7. Temporal graph model of how moves spread.
8. Strategy tests on the paper desk; dashboard views; writeup.

**Stretch:** active learning for labels · local open LLM baseline (Ollama) · Polymarket team-named sports markets · calibration (longshot bias) study · Hugging Face dataset of labeled pairs · VPS deployment · persistence model.

## How to work with me

- I want to **understand** the code. For pricing math, the projection, the LP, the models and the paper desk, explain the reasoning alongside the code.
- Small, reviewable changes on their own branches; run tests, ruff and mypy before saying it's done.
- If unsure about a link, fee, model or API behavior, say so and cite the source.
- If a result looks too good, suspect a bug first.
- Record decisions and findings in `docs/` as we go.
