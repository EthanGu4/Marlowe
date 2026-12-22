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
