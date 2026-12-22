"""Run the pair check over every verified link in one scan.

A violation is any pair whose two asks cost less than $1 before fees. All of them are kept,
not only the tradable ones, because the study's funnel starts from every violation and then
asks how many survive fees, then size.

There are over a million links, so the first pass is one vectorised join: each link is paired
with the two asks its bundle needs, and only pairs priced under $1 go on to the exact,
fee-aware ``check_pair``. Fees and size only ever lower the edge, so nothing is missed.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass

import polars as pl

from marlowe.checks.pairs import Outcome, PairCheck, bundle_outcomes, check_pair
from marlowe.links.link import Link
from marlowe.market_data import Market
from marlowe.money import ONE_DOLLAR
from marlowe.store.parquet import snapshot_from_row


def _ask_column(outcome: Outcome) -> str:
    return "yes_ask" if outcome is Outcome.YES else "no_ask"


@dataclass(frozen=True)
class CheckableLinks:
    """Verified links whose markets still have the rules they were verified against.

    Built once and reused for every scan: ``frame`` lists, per link, which ask column of
    each market the bundle buys (from ``bundle_outcomes``).
    """

    links: dict[str, Link]
    markets: dict[str, Market]
    frame: pl.DataFrame

    @classmethod
    def build(cls, links: Iterable[Link], markets: Mapping[str, Market]) -> "CheckableLinks":
        usable: dict[str, Link] = {}
        for link in links:
            market_a, market_b = markets.get(link.market_a), markets.get(link.market_b)
            if (
                market_a is not None
                and market_b is not None
                and market_a.rules_hash == link.rules_hash_a
                and market_b.rules_hash == link.rules_hash_b
            ):
                usable[link.id] = link
        rows = []
        for link_id, link in usable.items():
            outcome_a, outcome_b = bundle_outcomes(link.relation)
            rows.append(
                (
                    link_id,
                    link.market_a,
                    link.market_b,
                    _ask_column(outcome_a),
                    _ask_column(outcome_b),
                )
            )
        frame = pl.DataFrame(
            rows,
            schema={
                name: pl.String for name in ("link_id", "market_a", "market_b", "ask_a", "ask_b")
            },
            orient="row",
        )
        return cls(usable, dict(markets), frame)


def _priced_below_a_dollar(checkable: CheckableLinks, snapshots: pl.DataFrame) -> pl.DataFrame:
    """Links whose two needed asks sum to under $1 in this scan (missing asks drop out)."""
    asks = snapshots.select("market_id", "yes_ask", "no_ask")
    joined = checkable.frame.join(
        asks.rename({"yes_ask": "yes_a", "no_ask": "no_a"}),
        left_on="market_a",
        right_on="market_id",
    ).join(
        asks.rename({"yes_ask": "yes_b", "no_ask": "no_b"}),
        left_on="market_b",
        right_on="market_id",
    )
    price_a = pl.when(pl.col("ask_a") == "yes_ask").then("yes_a").otherwise("no_a")
    price_b = pl.when(pl.col("ask_b") == "yes_ask").then("yes_b").otherwise("no_b")
    return joined.filter(ONE_DOLLAR - price_a - price_b > 0)


def find_violations(checkable: CheckableLinks, snapshots: pl.DataFrame) -> list[PairCheck]:
    """Every linked pair priced below $1 in this scan, fully checked with fees and size."""
    candidates = _priced_below_a_dollar(checkable, snapshots)
    if candidates.is_empty():
        return []
    involved = set(candidates["market_a"]) | set(candidates["market_b"])
    records = {
        row["market_id"]: snapshot_from_row(row)
        for row in snapshots.filter(pl.col("market_id").is_in(involved)).iter_rows(named=True)
    }
    violations = []
    for link_id in candidates["link_id"]:
        link = checkable.links[link_id]
        check = check_pair(
            link,
            checkable.markets[link.market_a],
            checkable.markets[link.market_b],
            records[link.market_a],
            records[link.market_b],
        )
        if check is not None:
            violations.append(check)
    return violations
