"""Run the group check over every verified link group in one scan.

Solving a linear program for each of thousands of groups every scan would be slow, so a
closed-form test first picks out the groups that can be mispriced, and only those go to the
solver. For an exclusive group the test is exact, by linear-programming duality:

The cheapest bundle paying $1 in every outcome costs under $1 exactly when **no** set of
outcome probabilities agrees with every ask, i.e. no p where each instrument's chance of
paying is at most its ask. (The dual of the bundle LP searches for such p.) In an exclusive
group, "market i wins" has probability p_i and "none wins" has 1 - sum(p), so the asks say

    p_i <= yes_i   and   1 - p_i <= no_i,   that is   1 - no_i <= p_i <= yes_i,

with sum(p) <= 1. Such p exists unless one market has yes_i + no_i < $1, or the lower bounds
alone already add up past 1: sum_i (1 - no_i) > 1. Groups passing that test are consistent
and are skipped; the rest are solved exactly by ``check_group``. A missing ask just drops its
bound, which matches the solver having nothing to buy there.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass

import polars as pl

from marlowe.checks.lp_groups import GroupCheck, check_group
from marlowe.links.groups import GroupKind, LinkGroup
from marlowe.market_data import Market
from marlowe.money import SCALE
from marlowe.store.parquet import snapshot_from_row


@dataclass(frozen=True)
class CheckableGroups:
    """Verified groups whose markets all still have the rules they were verified against.

    ``members`` lists (group_id, market_id) once per member, for the vectorised pre-check.
    """

    groups: dict[str, LinkGroup]
    markets: dict[str, Market]
    members: pl.DataFrame

    @classmethod
    def build(cls, groups: Iterable[LinkGroup], markets: Mapping[str, Market]) -> "CheckableGroups":
        usable: dict[str, LinkGroup] = {}
        for group in groups:
            # The pre-check's bounds are those of an exclusive group; other kinds need their own.
            if group.kind is not GroupKind.EXCLUSIVE:
                continue
            current = [markets.get(market_id) for market_id in group.market_ids]
            if all(
                market is not None and market.rules_hash == rules_hash
                for market, rules_hash in zip(current, group.rules_hashes, strict=True)
            ):
                usable[group.id] = group
        members = pl.DataFrame(
            [
                (group_id, market_id)
                for group_id, group in usable.items()
                for market_id in group.market_ids
            ],
            schema={"group_id": pl.String, "market_id": pl.String},
            orient="row",
        )
        return cls(usable, dict(markets), members)


def possibly_mispriced(checkable: CheckableGroups, snapshots: pl.DataFrame) -> list[str]:
    """Ids of groups whose asks admit no consistent probabilities (see the module docstring)."""
    asks = snapshots.select("market_id", "yes_ask", "no_ask")
    per_group = (
        checkable.members.join(asks, on="market_id", how="left")
        .group_by("group_id")
        .agg(
            lower_bounds=(SCALE - pl.col("no_ask")).fill_null(0).sum(),
            crossed=((pl.col("yes_ask") + pl.col("no_ask")) < SCALE).fill_null(False).any(),
        )
    )
    flagged = per_group.filter((pl.col("lower_bounds") > SCALE) | pl.col("crossed"))
    return sorted(flagged["group_id"])


def find_group_violations(checkable: CheckableGroups, snapshots: pl.DataFrame) -> list[GroupCheck]:
    """Every group priced so a bundle beats $1 in this scan, fully checked with fees and size."""
    candidates = possibly_mispriced(checkable, snapshots)
    if not candidates:
        return []
    involved = {
        market_id for group_id in candidates for market_id in checkable.groups[group_id].market_ids
    }
    records = {
        row["market_id"]: snapshot_from_row(row)
        for row in snapshots.filter(pl.col("market_id").is_in(involved)).iter_rows(named=True)
    }
    violations = []
    for group_id in candidates:
        check = check_group(checkable.groups[group_id], checkable.markets, records)
        if check is not None:
            violations.append(check)
    return violations
