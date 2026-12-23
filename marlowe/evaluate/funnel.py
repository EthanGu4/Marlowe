"""The funnel: how much apparent mispricing survives each test of being real money.

Every violation episode passes, or fails, these stages in order:

1. **seen**: some bundle cost under $1 before fees, in at least one scan;
2. **after fees**: still under $1 with both venues' fees on every leg;
3. **tradable**: cleared the 1c buffer at the minimum size (flagged);
4. **entered**: still cleared it one scan later, at the prices then (the paper desk);
5. **open**: entered and not yet resolved.

Each stage is a subset of the one before, so the drop between stages says where apparent edge
goes to die: fees, thin books, or speed.
"""

from dataclasses import dataclass

import polars as pl

STAGES = ("seen", "after fees", "tradable", "entered", "open")


@dataclass(frozen=True)
class FunnelStage:
    stage: str
    episodes: int


def funnel(violations: pl.DataFrame, trades: pl.DataFrame) -> list[FunnelStage]:
    """Episode counts per stage from the violations and paper trades exports."""
    entered = trades.filter(pl.col("status") != "gone")
    counts = [
        violations.height,
        violations.filter(pl.col("max_net_edge_per_share") > 0).height,
        violations.filter(pl.col("flagged_scans") > 0).height,
        entered.height,
        entered.filter(pl.col("status") == "open").height,
    ]
    return [FunnelStage(stage, count) for stage, count in zip(STAGES, counts, strict=True)]
