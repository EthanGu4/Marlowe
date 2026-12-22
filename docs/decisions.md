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

## Kalshi request rate (2026-12-22)

**Decision:** default to 4 requests/second against Kalshi, down from 10.

**Why:** unauthenticated, 10 rps drew bursts of HTTP 429 at the start of every scan. With 4 rps
set through `.env`, 47 overnight scans (2026-12-22, 08:43 to 12:33 UTC) stored every Kalshi market
without a failed venue. The Kalshi half of a scan takes about 2 minutes at this rate, still inside
the 5-minute interval.
