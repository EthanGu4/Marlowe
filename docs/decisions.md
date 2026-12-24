# Decisions

Short records of choices that shape the code, newest last. Each says what was decided, why,
and what evidence it rests on.

## 2026-12-21: Money in integer micro-dollars, not cents

**Decision.** Store every price, fee and cost as integer micro-dollars (1e-6 USD) and every
contract count as integer micro-shares (`marlowe/money.py`). Round to a venue's precision only
where that venue rounds, inside `checks/fees.py`.

**Why.** The original rule was integer cents, but live data on 2026-12-21 showed both venues
quote below a cent:

- Polymarket: every market sampled from `GET /markets/keyset` had `orderPriceMinTickSize`
  0.001; order books quote prices such as `0.024`.
- Kalshi: markets use `price_level_structure` `center_deci_edge_centi_cent` (steps of $0.0001
  below 1c and above 99c, $0.001 between), and 192 of 1,000 open markets had sub-cent asks
  such as `0.3730`. Sizes are fractional (`yes_ask_size_fp` = `"13.00"`).
- Fees: Polymarket rounds fees to 5 decimals; Kalshi rounds the trade fee up to $0.000001
  (https://docs.kalshi.com/getting_started/fee_rounding.md).

Rounding these to cents would change executable prices and edges near 0 and 1. Six decimals
hold every value both venues publish, so parsing never rounds and the math stays integer.

## 2026-12-21: Kalshi taker fee rounds up to $0.000001; coefficient unverified

**Decision.** `kalshi_taker_fee` computes `0.07 * C * P * (1 - P) * fee_multiplier` and rounds
it up to the micro-dollar.

**Why.** Kalshi's docs say the trade fee is the "fee from the fee model, rounded up to the
nearest $0.000001" (https://docs.kalshi.com/getting_started/fee_rounding.md), not to the cent
as the project guide first said. Balances are then aligned to $0.0001 (accounts opened on
kalshi.com) or $0.01 (other members), which can add up to 1c per order; the 1c flag buffer
covers it.

**Open.** The 0.07 coefficient comes from the project guide. The official schedule
(https://kalshi.com/fee-schedule) returned HTTP 429/404 to automated fetches on 2026-12-21.
It must be checked by hand before any result that depends on Kalshi fees is reported.

## 2026-12-21: Top-of-book sources

- **Kalshi:** best bid and ask with sizes come from the nested markets in `GET /events`, one
  request per 200 events. Kalshi caches these list responses briefly, so prices can trail the
  live book by seconds; at a 5-minute cadence that is acceptable. A No ask on Kalshi is a Yes
  bid at $1 - price, so the No side is derived from the Yes side.
- **Polymarket:** Gamma's `bestBid`/`bestAsk` carry no size, so prices come from CLOB
  `POST /books` (500 tokens per request). The best level is chosen by price, not by list
  position. The snapshot time is the later of the two token books' timestamps.

## 2026-12-21: Scope of Week 1 ingest

- Categories: Kalshi series whose primary category is Sports, Politics or Elections;
  Polymarket tags 1 (Sports) and 2 (Politics). The Kalshi `category` filter also matches
  secondary categories, so primaries are re-checked in code.
- Polymarket: only Yes/No markets with a v1 order book. Markets with other outcome labels
  and v2 markets (no `clobTokenIds`) are skipped for now.
- Polymarket volume is reported in USDC, not shares, so `snapshots.volume` is left empty for
  Polymarket rather than mixing units.
- DuckDB allows one writer per file: while `marlowe scan` runs, analysis should read the
  Parquet snapshots directly or open a copy of the database.

## 2026-12-22: Structural links and how they are verified

**Decision.** Week 2 finds two kinds of link within a single venue event: threshold ladders
(Kalshi strikes, "60,000+ yards" implies "50,000+ yards") and exclusive events (Kalshi
`mutually_exclusive`, Polymarket `negRisk`: any two candidates exclude each other). A link is
verified only if the two markets' question and rules differ solely in words from their own
outcome labels: numbers only for ladder rungs, names too for candidates. Identical terms do
not verify, since then nothing written says what separates the markets.

**Why.** Rule 6 says a link is real only if the resolution rules agree. Template-made markets
make that checkable mechanically; anything the check cannot explain is left for human review.

## 2026-12-22: Bug found by a result that looked too good

The first live check flagged 13,419 tradable violations in one scan. Every top flag was a
Kalshi player-prop ladder: one event ("Buffalo vs Denver: Receiving Yards") holds a ladder per
player, and the finder compared rungs across players ("Pat Bryant 60+" vs "James Cook III
40+"). The verifier also passed them, because it allowed any label word, names included.

**Fix, in two layers.** Ladders now group by the `custom_strike` ids Kalshi attaches to each
rung (schema version 3, `markets.underlying`), and ladder links may differ only in numbers.
After the fix the same scan had 4 violations, none tradable after fees. Regression tests in
`tests/links/` reproduce both failures.

## 2026-12-22: Scale of the link set

One scan of Sports, Politics and Elections yields about 1.7 million structural links (1.65
million verified), mostly pairs inside large exclusive events (some have ~250 markets). To
keep checks fast: each market's terms are reduced once (`MarketTerms`), so verifying a pair is
a tuple comparison; the scanner re-derives links only for events whose markets or rules
changed; and each scan is prefiltered with one Polars join, so only pairs priced under $1 get
the exact fee-aware check. Pairwise `excludes` is a weak test for big events; the LP over whole
groups (Week 4) is the proper check there.

## 2026-12-22: Violations are episodes across consecutive scans

Every pair priced under $1 before fees is recorded, so the funnel can start from all of them.
An episode continues only while each next scan still shows it; a missed scan ends it, since
Marlowe cannot know a mispricing lasted through a gap it did not observe. A violation is
flagged when its net edge per share beats `MARLOWE_FLAG_BUFFER_DOLLARS` (1c) at a bundle of
at least `MARLOWE_FLAG_MIN_SHARES` (10). Old scans are checked with current links and rules;
links whose rules changed since verification are skipped, not misapplied.

## 2026-12-22: Kalshi request rate of 4 per second

**Decision.** default to 4 requests/second against Kalshi, down from 10.

**Why.** unauthenticated, 10 rps drew bursts of HTTP 429 at the start of every scan. With 4 rps
set through `.env`, 47 overnight scans (2026-12-22, 08:43 to 12:33 UTC) stored every Kalshi market
without a failed venue. The Kalshi half of a scan takes about 2 minutes at this rate, still inside
the 5-minute interval.

## 2026-12-22: Research data lives apart from the scanner's database

**Decision.** the scanner exports the markets table to `data/markets.parquet` after every scan.
Candidates, hand labels and LLM judgements live in a second database, `data/research.duckdb`.

**Why.** DuckDB allows one writing process per database file, and the scanner holds
`marlowe.duckdb` open around the clock. Labeling 200 pairs takes hours; stopping the scanner for
that would leave gaps in the price history. With the split, research commands never open the
scanner's database. The export is swapped in atomically, and on Windows a swap that collides
with a reader is skipped with a warning and redone next scan.

## 2026-12-22: Candidate pairs by embedding

**Decision.** embed each market's question plus rules with `all-MiniLM-L6-v2` (local, CPU) and
take each market's 5 nearest neighbours with cosine similarity of at least 0.6, keeping only
pairs from different events, in the same category group (Kalshi's Elections counts as
Politics), closing within 45 days of each other. Cross-venue pairs go first in the queue, then
by similarity.

**Why.** same-event links are already structural. The links worth an LLM call are the ones the
venues never state, and those pairs read alike, so nearest neighbours are a cheap high-recall
shortlist. Search is exact (blocked matrix products), so there is no approximate index to tune.

**Measured.** embedding all ~125,000 active markets takes about 27 minutes on this laptop (16
threads). Cutting the input to 128 tokens was only 1.5x faster and changed 20% of nearest
neighbours, so the model keeps its 256-token window. Vectors are cached by market, rules hash
and model, so later runs embed only new or edited markets.

## 2026-12-22: LLM judging through Message Batches under a hard cap

**Decision.** Claude Opus 5.5 at medium effort judges each pair through the Message Batches API,
returning one relation, a confidence, verbatim quotes from each market and a sentence of
reasoning, enforced by structured outputs and validated again with Pydantic. The user chose
Opus for accuracy and a $10 cap.

**Why and how.**
- Batches cost half the normal price; results within the hour are fine for this study.
- The cap is checked before every batch against spend already recorded, plus the worst case of
  every uncollected batch, plus the worst case of the new one. A request's worst case prices
  the prompt's UTF-8 bytes plus a fixed allowance at the dearest input rate, and `max_tokens` at
  the output rate (a token covers at least one byte). Spend can therefore never pass the cap,
  even if a run dies halfway; the next run collects the batch it left behind.
- At about 1 to 1.5 cents a pair, $10 covers roughly 700 to 1,500 pairs, not the whole queue.
  So the queue order (cross-venue first) decides what gets judged.
- Every quote must appear in its market's text (case and whitespace aside), and a claimed link
  must quote both markets; otherwise the evaluation and pipeline treat the answer as no link.
- Refusals, truncations and invalid answers were billed, so they are stored and never re-sent.
  Errored or expired requests were not, so they are retried.
- Server-side refusal fallbacks are not used: the Batches API rejects them.
- Cache keys are both rules hashes, the model and a prompt version, so an edited rule or a
  changed prompt never reuses a stale answer.

**Unverified.** the per-token prices in `config.py` come from Anthropic's pricing table as
cached in the Claude API reference on 2026-11-03. Check them against the live pricing page
before a large run.

## 2026-12-22: How the finder is evaluated

**Decision.** hand labels are a seeded uniform sample of 200 pairs from the first 1,000 in the
candidate queue, which is the same population the LLM judges. Precision and recall count a
link as right only if the relation matches exactly, direction included, and come with 95%
Wilson intervals. A judgement counts only if it was made against the same rules as the label.

**Why.** a sample from the judged population makes the measured precision and recall hold for
what the finder actually sees. Calling "A implies B" as "B implies A" would buy the wrong
bundle, so it is not partly right. With about 200 labels and few true links among them, the
intervals will be wide, and the writeup should say so.

## 2026-12-23: Groups of three or more markets, checked by linear program

**Decision.** every exclusive event with at least three markets (the venue says at most one
resolves Yes) becomes a link group. Its outcomes are "market i alone wins" for each i plus
"none wins". The check solves `min c^T x s.t. A x >= 1, x >= 0` over every Yes and No ask with
HiGHS (`scipy.optimize.linprog`): once with the asks alone, whose shortfall below $1 is the
gross edge, and once with each ask plus its one-share fee, to choose the bundle after fees.
That bundle is scaled to the sizes on offer, rounded down to whole micro-shares and priced
with the venues' exact fees. Its guaranteed payout is recomputed from the rounded shares in
every outcome.

**Why.**
- Pairs miss mispricings that only exist across a group. Three Nos at 66c: every pair costs
  $1.32 for $1, but all three cost $1.98 and pay at least $2.
- The "none wins" outcome is always kept. Marlowe does not assume an event is exhaustive (a
  venue may settle every market No, or have an outcome it does not list). An extra outcome
  only makes the check stricter. As a result, "buy every Yes" is never treated as a sure thing.
- Running the solver on all ~3,600 groups each scan would be slow, so a closed-form test picks
  the groups to solve. By LP duality a group is mispriced exactly when no probabilities fit all
  its asks. For an exclusive group that means some market has yes + no < $1, or
  `sum(1 - no_ask) > 1`. A property test checks this test never skips a group the solver
  would flag.
- Members whose rules differ from the event's template beyond their names, or duplicate
  another member word for word, are left out. The same rule applies to exclusive pairs. A
  group with fewer than three agreeing members stays unverified, with all its members, for
  review.
- Threshold ladders are not made into groups. A ladder of one-sided thresholds is a chain,
  and a chain's prices are consistent exactly when every pair is, which the pair check already
  covers. Ladders that mix bucket types (between, above, below) could add something, but there
  were only about 35 of them on 2026-12-22.
- The pair and group checks keep separate ledgers of checked scans (`checked_scans`,
  `checked_group_scans`), so the group check backfilled the scans the pair check had already
  done.

**Finding (49 overnight scans, 2026-12-22).** 2,229 of 3,612 groups verified. The group check
found 42 violation episodes (617 scan observations), against 6 episodes for pairs. They are
mostly "buy every No" bundles across big candidate fields (9 to 46 legs). The largest gross
edge was 0.67c per $1 of payout. After fees, only two groups ever made money, both far below
the 1c buffer, so none was flagged:
- the Polymarket first-round vote in Wallis-et-Futuna, at 0.38c per $1 on up to $3 of payout,
  open all 49 scans;
- the Polymarket 2026-27 receiving touchdowns leader, at 0.05c per $1 on $18.81, in 7 short
  episodes. A group violation whose best bundle has two legs
repeats a pair violation; one of the 13 in the last scan did.

## 2026-12-24: The hand labels, and a free NLI baseline

**The labels.** 200 cross-venue pairs (Kalshi A, Polymarket B), drawn at random from the top
1,000 of the candidate queue: 92 equivalent, 37 B implies A, 8 A implies B, 21 excludes, 41 no
link, 1 unsure. The pool is the most similar cross-venue pairs, so a few big families dominate:
the 200 come from only 57 Kalshi events, and the Vox ministries and Jeffries vote counts are a
quarter of them. Pairs from one event are correlated, so the report's intervals, which assume
independent pairs, are too narrow; a future sample should cap pairs per event.

A consistency check by title flagged 10 labels to re-read (`marlowe relabel`): six clear slips
(different people or chambers marked equivalent, two number ranges) and four that depend on
the rules (cricket "Draw/Tie" against "Draw", "out" against "announced out"). Any correction
is the labeler's own call, made against the full rules; corrected labels note what they
replaced.

**The NLI baseline.** `cross-encoder/nli-roberta-base`, zero-shot, reading each market's
question and rules (cut to the model's 512 tokens) in both directions: entailment both ways is
equivalent, one way an implication, contradiction either way excludes. RoBERTa rather than
DeBERTa-v3 because DeBERTa's tokenizer needs `sentencepiece`, a new dependency, for a
baseline. On the 199 usable labels, before the corrections above, at entailment >= 0.5:

| | |
|---|---|
| precision | 27.6% (16/58, 95% CI 18% to 40%) |
| recall | 10.2% (16/157, 95% CI 6% to 16%) |

It almost never sees equivalence (0 of 91), and it reads many one-way implications as
contradictions (22 of 37 "B implies A" became "excludes"): the rules of two venues' versions
of one question read alike but share no premise and hypothesis structure. Zero-shot NLI is not
a usable link finder here; it is the floor a fine-tuned model or the LLM has to beat.

## 2026-12-24: Hand-labeled links reach the price checks

A hand label is the one link evidence a person checked against both markets' full rules, so
labels that claim a link become verified links (`source = human`): "A implies B" one link,
"B implies A" the same turned round, equivalent both directions, excludes one unordered link.
They carry the rules hashes the person read, so a rules change on either market drops the link
until someone judges the new rules.

- The research commands write the link labels to `data/labeled_links.parquet` after `label`
  and `relabel`; the scanner reads it each cycle. A file, not a shared database, for the same
  reason the scanner exports markets: neither side ever waits on the other's DuckDB lock.
- The labeled links have their own ledger (`checked_labeled_scans`, violations with subject
  `labeled_link`). A fingerprint of the links is kept in `ledger_state`; when labels change,
  the ledger and its violations are cleared and every scan on disk is checked again with the
  current labels. A link a person takes back is marked unverified in `links`.

**Finding (84 scans, 2026-12-22 to 12-23, labels before the ten re-checks).** The 157 link
labels give 248 links. 1,964 violation observations; 23 flagged episodes on 10 links.

- The three largest edges came from three of the labels the consistency check flagged as
  slips: House against Senate subpoena of Kash Patel (22c per $1 after fees), West Virginia
  against Virginia data center moratoriums (10c), Elon Musk against Eric Trump subpoenas
  (10c). Wrong links make the most attractive fake arbitrage: this is rule 6 in action.
- The rest are small and real-looking, the two venues disagreeing by a few points on the same
  question: Howard Lutnick leaving the administration (Kalshi Yes 62c, Polymarket Yes 57c:
  Polymarket Yes plus Kalshi No costs 96c, about 2.1c per $1 after both fees, on 200 shares,
  $4.22 in all, checked by hand), Andy Beshear for VP (1.3c, $2.58), Tucker Carlson in the New
  Hampshire, Nevada and South Carolina primaries (1.0 to 1.7c, under $1.25 each), James
  Talarico for VP (1.3c, $0.35), Jensen Huang subpoena (1.0c, $0.10).
- All of them settle in 2028. 2.1c per $1 held for a year is about 2% a year, and 1.3c held
  for 23 months is under 1% a year: below what cash earns. Long-dated cross-venue gaps are
  real but not worth the capital. Short-dated pairs (games, events days away) would turn
  capital over fast enough to matter, but Polymarket's sports markets named by team are not
  ingested yet, so the candidate queue holds almost none.
- The rules still differ at the edges even on true pairs: Kalshi's Beshear market resolves Yes
  if he accepts the nomination, Polymarket's on the first nominee who accepts, so a late
  replacement would split them.

## 2026-12-24: The paper desk

- **When it enters.** One trade per violation episode, at the first scan the episode clears
  the buffer at real size (`violations.first_flagged_ts`, schema version 5). The desk enters at
  the *next* scan on disk, at that scan's asks, re-pricing the bundle with fees and size from
  scratch. If the bundle no longer clears the buffer then, the trade is recorded as `gone`:
  the honest count of chances no one could have taken. Tests pin both cases (entry at the
  later, narrower price; a gap closed by the next scan).
- **What it holds.** Every leg to resolution. Settlement pays $1 a share on legs whose outcome
  is the market's result and checks the total against the guarantee; less means `broken`,
  a link that allowed an outcome it ruled out, logged as an error. A property test checks
  that any entered bundle pays its guarantee in every outcome its link allows.
- **What it reports.** Return on locked capital (cost plus fees) until the last leg's market
  closes, annualized simply (total x 365 / days), not compounded, since the money cannot be
  reused before then.
- Trade ids are the subject id plus detection time, so re-checking history (a label change
  restarts the hand-labeled ledger) never enters the same chance twice.
- Not yet: the scanner ingests open markets only, so results never arrive and nothing settles.
  A results fetch for the markets in open trades is the next piece.

**First run (86 scans to 2026-12-23 22:00 UTC, corrected labels).** The three fake edges from
mislabeled pairs are gone. 20 flagged episodes: 12 had closed by the next scan (10 of them
Tucker Carlson in New Hampshire, flickering in and out), 8 were entered. $546 of capital for
$8.58 of guaranteed profit, 1.0% to 2.1% per trade, but locked until 2027 or 2028: 0.5% to 2.1%
a year. The largest is Howard Lutnick leaving the administration, $195.82 for $4.18 by
January 2028. Real cross-venue disagreement, but long-dated gaps pay less than cash.

## 2026-12-24: The dashboard

- Streamlit (already in the planned stack) with Altair charts, run with
  `uv run streamlit run marlowe/app/main.py`. It listens on localhost only
  (`.streamlit/config.toml`).
- It never opens the scanner's database, which DuckDB lets only one process hold: the scanner
  rewrites `data/reports/{violations,paper_trades,checked_scans}.parquet` after every round of
  checks, and the dashboard reads those, `markets.parquet` and the snapshot files.
- Charts follow one set of rules: one y-axis each, colour by venue from a colour-blind-checked
  pair (blue, orange), tooltips on every mark, light theme (the palette is checked against
  white). Price lines break wherever no scan ran for more than 15 minutes, so a night the
  scanner was off is never drawn as prices holding still.
- The funnel (`evaluate/funnel.py`) counts episodes at each stage: seen, after fees, tradable
  (cleared the buffer at real size), entered a scan later, still open.


## 2026-12-24: Settling paper trades against real results

- After every scan, the scanner asks the venues about markets held in open paper trades whose
  close time has passed (`ingest/results.py`): Kalshi `GET /markets/{ticker}`, Polymarket Gamma
  `GET /markets?condition_ids=...`. A handful of requests per scan at most.
- Kalshi counts as resolved only at `status` `finalized` or `settled` with `result` `yes` or
  `no`. Polymarket only when `closed` and `outcomePrices` are exactly 1 and 0 on a Yes/No
  market; a 50-50 split, or closed but unresolved, waits. Both shapes come from live responses
  read on 2026-12-23 (recorded in `tests/fixtures`).
- A stored result is never overwritten by the open-market scan (`coalesce` in the upsert).
- The desk then settles each trade once all its legs have a result, and logs an error if a
  payout falls below its guarantee, which would mean a link was wrong.
- Until a held market closes this does nothing: today's 8 trades resolve in 2027 and 2028.

## 2026-12-24: New direction, the market graph

- The broad arbitrage scan answered its question: inside one venue, fees absorb every gap;
  across venues, gaps beat fees but are long-dated and return less than cash. Scanning more
  of the same will not change that.
- The project now uses the links as a graph: a coherence engine (fair prices from every linked
  market), a link classifier trained on venue-defined links, and a price-discovery study of
  which venue leads. See the roadmap in `README.md`.
- Free models only. The paid Claude labeling path (Message Batches, a $10 cap) never ran and
  was removed; it is in git history before this date. The zero-shot NLI model stays as the
  baseline for the trained classifier.
- The Kalshi 0.07 taker coefficient was confirmed by hand on the official fee schedule.

## 2026-12-24: The focused scan

- `marlowe focus` polls only the markets in hand-verified links, every 30 seconds, so price
  discovery can be measured at a finer grain than the broad scan's 5 minutes. On 2026-12-24
  that is 273 markets (137 Kalshi, 136 Polymarket); one live scan priced 271 of them in about
  6 seconds (one Kalshi game had closed and one Polymarket market had no book).
- Kalshi: `GET /markets?tickers=a,b,...`, 100 per request. Polymarket: token ids from Gamma
  `GET /markets?condition_ids=...` (looked up once, refreshed hourly), then `POST /books`.
- **Gamma returns 20 markets per request unless given a `limit`**, whatever the number of ids:
  the first live run priced only 60 of 136 Polymarket markets. Every lookup now names its limit.
- It runs as its own process beside the broad scan and never opens the database: the market
  list is the labeled links export, reread when the file changes, and snapshots go to
  `data/focus/date=.../HHMMSS-focus.parquet`, buffered and written every 10 minutes and on exit
  (about 144 files a day instead of 2,880). Its rate budgets (Kalshi 1/s, Polymarket 2/s) add
  to the broad scan's (4/s and 20/s); Kalshi refused requests at 10/s.
- **Event neighbours (same day):** the focus list now also holds every other open market in
  the events of linked markets, so the coherence engine sees whole fields (every 2028
  nominee, not only the one labeled). 273 markets became 1,605 across 105 events; one live
  scan priced 1,565 of them in 11 seconds. The list is rebuilt whenever the markets export
  changes; Polymarket lookups for markets already known are not redone until the hourly
  refresh. Expect very roughly 100 MB of focused data a day.

## 2026-12-24: The coherence engine

- **What it computes.** Each quote is read as a range: the market's probability lies between
  its bid and its ask (a missing bid counts as 0, a missing ask as 1). The links are linear
  constraints: A implies B is q_A <= q_B, A excludes B is q_A + q_B <= 1, an exclusive group is
  sum q <= 1, equivalent is implies both ways. The engine finds the probabilities q that obey
  every link and leave the quoted ranges least, measured by KL divergence, which treats a move
  from 1c to 2c as bigger than one from 50c to 51c.
- **Two stages.** Stage 1 minimises the KL from the ranges; its optimum is the
  **incoherence**, zero whenever some coherent q fits inside every quote. Above zero, by
  Farkas' lemma, the quotes allow a bundle that pays at least its cost in every outcome the
  links allow: an arbitrage before fees. Stage 2 keeps that coherence (each market may sit
  only between its range and its stage 1 value) and takes the answer nearest the midpoints,
  so every market gets one fair price.
- **Why KL from the range, not from the midpoint.** The first trial pulled everything toward
  the midpoints, and on one scan dragged an NHL favourite from 54c to 32c to satisfy links to
  thin markets with wide spreads. Measured from the range, a wide spread costs nothing to move
  within, so thin markets give way and tight ones hold: the favourite stayed at 53.9c.
- **Solver.** cvxpy with Clarabel (an interior-point conic solver that proves optimality),
  then Clarabel with looser tolerances, then SCS. Only a proven optimum is accepted, and the
  answer is checked against every link (at most 1e-6 broken). Tolerances are 1e-7, a thousand
  times finer than the finest tick (0.01c), and the first backfill, at 1e-9, spent 4 minutes each on two scans and still failed.
  Quotes are clipped to [0.0001, 0.9999] so the logarithms stay finite.
- **The graph** is the focus list's markets (linked markets and the rest of their events),
  their structural links and groups, and the hand-labeled links: 1,605 markets and 452
  constraints on 2026-12-24. Links are facts about the rules, so today's graph is used for
  every past scan; each scan is priced from its own quotes only.
- **First results, 138 broad scans (2026-12-22 to 24), 92 seconds in all.** About 993 markets
  are priced per scan. The median market does not move (a coherent point lies inside its
  quote); the 95th percentile moves 3.6c from its midpoint, mostly inside its spread. About 52
  markets a scan sit outside their quotes, in about 10 incoherent components. The largest
  persistent tensions are cross-venue twins: Mike Waltz leaving as press secretary (Kalshi
  and Polymarket each pushed about 2c outside their quotes in all 138 scans) and Howard
  Lutnick leaving the administration (about 1.6c). These are the long-dated gaps the paper
  desk already found, now seen as a whole graph.
- Fair prices are stored per scan in `data/fair/date=.../HHMMSS-fair.parquet`. The broad scan
  prices its 12 newest unpriced scans each cycle; `marlowe coherence` backfills all of them.

## 2026-12-24: The settled-history dataset (Kalshi)

- **Why.** The coherence engine's test is whether fair prices beat market prices at predicting
  how markets settle. That needs markets that have already settled, with the quotes they had
  before. The scanner only started on 2026-12-22, so the venues' own history fills the gap.
- **Kalshi serves what is needed.** `GET /events?series_ticker=...&status=settled
  &with_nested_markets=true&min_close_ts=...` lists settled events with each market's
  result; `GET /markets/candlesticks` gives hourly candles with the Yes bid and ask at each
  hour's close, for up to 10,000 candles per request across many markets (the API's error
  message says so). Sizes are not included, so this history scores forecasts and never prices
  a trade (rule 4).
- **Polymarket is weaker and comes later.** Its old CLOB price history is retired; the new
  `data-api.polymarket.com/v2/prices-history` gives one price per hour (no bid or ask), in
  windows of at most 15 days per request. Usable for Brier scores as a point forecast.
- **What is fetched.** Series in the tracked categories that list an open event today (about
  2,900 of Kalshi's 10,000 tracked; listing every dormant series would cost hours of requests
  for nothing). Per series, its 8 most recent events that closed in the last 30 days and hold
  two or more settled binary markets (a lone market has no link inside its event). Quotes from
  at most 14 days before each close, and none after the close. Voided markets are dropped.
- **Unfiltered listing is useless:** one day of settled Kalshi markets was 30,000+, 89% of
  them auto-generated multi-event combos (`KXMVECROSSCATEGORY`). Going series by series
  avoids them.
- **Budget and resumability.** 1 request per second, a third Kalshi budget beside the broad
  (4/s) and focused (1/s) scans. A busy series (NBA player points: 436 markets, 8 games,
  6,500 two-sided hourly quotes) takes about 9 requests; most politics series have nothing
  settled and take one. One file per series under `data/history/`; a series on disk is
  skipped, so the download can stop and resume.
- **Bias to keep in mind.** Choosing series that are alive today, and their most recent
  events, favours recurring markets (sports, polls) over one-off political events. The
  evaluation reports results by category for that reason.
