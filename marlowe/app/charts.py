"""Chart builders for the dashboard: pure functions from frames to Altair charts.

Kept apart from the page so each is testable and the page reads as layout. Style follows one
set of rules: one y-axis per chart, 2px lines, rounded bar ends, recessive grid, a tooltip on
every mark, and colour by identity (the venue), from a colour-blind-checked palette.
"""

from collections.abc import Sequence
from datetime import timedelta
from typing import cast

import altair as alt
import polars as pl

from marlowe.evaluate.funnel import FunnelStage

SERIES = ["#257de0", "#f47230"]  # categorical slots 1 and 2 (blue, orange), validated pair
INK = "#666666"  # secondary text and reference lines
GRID = "#e6e6e6"
# Scans run every 5 minutes and take a few; a longer silence means the scanner was off.
MAX_SCAN_GAP = timedelta(minutes=15)


Chart = alt.Chart | alt.LayerChart


def _style(chart: Chart) -> Chart:
    """Recessive axes and grid, no frame around the plot."""
    styled = chart.configure_axis(
        gridColor=GRID, domainColor=GRID, tickColor=GRID, labelColor=INK, titleColor=INK
    ).configure_view(stroke=None)
    return cast(Chart, styled)


def split_at_gaps(frame: pl.DataFrame, by: Sequence[str] = ()) -> pl.DataFrame:
    """Number the unbroken runs of scans, so a line is never drawn across time not observed."""
    keys = list(by)
    gap = pl.col("scan_ts").diff().over(keys) if keys else pl.col("scan_ts").diff()
    run = (gap > MAX_SCAN_GAP).fill_null(False).cast(pl.Int32).cum_sum()
    return frame.sort([*keys, "scan_ts"]).with_columns(
        (run.over(keys) if keys else run).alias("run")
    )


def funnel_chart(stages: Sequence[FunnelStage]) -> Chart:
    """Episodes left at each stage, as horizontal bars labelled with their counts."""
    data = pl.DataFrame(
        {"stage": [s.stage for s in stages], "episodes": [s.episodes for s in stages]}
    )
    order = [s.stage for s in stages]
    base = alt.Chart(data.to_pandas()).encode(
        y=alt.Y("stage:N", sort=order, title=None),
        x=alt.X("episodes:Q", title="violation episodes"),
        tooltip=["stage:N", "episodes:Q"],
    )
    bars = base.mark_bar(color=SERIES[0], cornerRadiusEnd=4, height=22)
    labels = base.mark_text(align="left", dx=4, color=INK).encode(text="episodes:Q")
    return _style((bars + labels).properties(height=40 * len(order)))


def bundle_cost_history(history: pl.DataFrame, legs: Sequence[tuple[str, str]]) -> pl.DataFrame:
    """What the bundle's legs cost together in each scan, per $1 of guaranteed payout.

    ``legs`` are (market id, "yes" or "no") pairs; a scan missing any leg's ask is dropped.
    """
    if history.is_empty():
        return pl.DataFrame(schema={"scan_ts": pl.Datetime, "cost": pl.Float64})
    parts = [
        history.filter(pl.col("market_id") == market_id).select(
            "scan_ts", pl.col(f"{outcome}_ask").alias(f"leg{index}")
        )
        for index, (market_id, outcome) in enumerate(legs)
    ]
    joined = parts[0]
    for part in parts[1:]:
        joined = joined.join(part, on="scan_ts", how="inner")
    return (
        joined.drop_nulls()
        .select("scan_ts", pl.sum_horizontal(pl.exclude("scan_ts")).alias("cost"))
        .sort("scan_ts")
    )


def bundle_cost_chart(costs: pl.DataFrame) -> Chart:
    """The bundle's cost over time against the $1 it pays: below the line is a mispricing."""
    line = (
        alt.Chart(split_at_gaps(costs).to_pandas())
        .mark_line(color=SERIES[0], strokeWidth=2, interpolate="step-after")
        .encode(
            x=alt.X("scan_ts:T", title="scan (UTC)"),
            detail="run:N",
            y=alt.Y("cost:Q", title="bundle cost before fees ($)", scale=alt.Scale(zero=False)),
            tooltip=[alt.Tooltip("scan_ts:T", title="scan"), alt.Tooltip("cost:Q", format="$.3f")],
        )
    )
    payout = (
        alt.Chart(pl.DataFrame({"y": [1.0]}).to_pandas())
        .mark_rule(color=INK, strokeDash=[4, 4])
        .encode(y="y:Q")
    )
    label = (
        alt.Chart(pl.DataFrame({"y": [1.0], "text": ["pays $1"]}).to_pandas())
        .mark_text(align="left", dy=-6, color=INK)
        .encode(y="y:Q", text="text:N", x=alt.value(4))
    )
    return _style((line + payout + label).properties(height=260))


def asks_chart(history: pl.DataFrame, names: dict[str, str]) -> Chart:
    """Each market's Yes ask over time, one line per market, coloured in a fixed order."""
    data = split_at_gaps(
        history.with_columns(
            pl.col("market_id").replace_strict(names, default=pl.col("market_id")).alias("market")
        ),
        by=["market"],
    ).to_pandas()
    order = list(dict.fromkeys(names.values()))
    return _style(
        alt.Chart(data)
        .mark_line(strokeWidth=2, interpolate="step-after", point=alt.OverlayMarkDef(size=20))
        .encode(
            x=alt.X("scan_ts:T", title="scan (UTC)"),
            y=alt.Y("yes_ask:Q", title="Yes ask ($)", scale=alt.Scale(zero=False)),
            detail="run:N",
            color=alt.Color(
                "market:N",
                sort=order,
                scale=alt.Scale(domain=order, range=SERIES[: len(order)]),
                legend=alt.Legend(orient="top", title=None, labelLimit=500),
            ),
            tooltip=[
                alt.Tooltip("scan_ts:T", title="scan"),
                "market:N",
                alt.Tooltip("yes_ask:Q", format="$.3f", title="Yes ask"),
                alt.Tooltip("no_ask:Q", format="$.3f", title="No ask"),
                alt.Tooltip("yes_ask_size:Q", format=",.0f", title="Yes size"),
            ],
        )
        .properties(height=260)
    )


def returns_chart(table: pl.DataFrame, benchmark: float) -> Chart:
    """Each entered trade's locked-in yearly return against a cash benchmark."""
    data = table.to_pandas()
    bars = (
        alt.Chart(data)
        .mark_bar(color=SERIES[0], cornerRadiusEnd=4, height=16)
        .encode(
            y=alt.Y("bundle:N", title=None, sort="-x", axis=alt.Axis(labelLimit=420)),
            x=alt.X("per year:Q", title="guaranteed return per year", axis=alt.Axis(format="%")),
            tooltip=[
                "bundle:N",
                alt.Tooltip("capital $:Q", format="$,.2f"),
                alt.Tooltip("profit $:Q", format="$,.2f"),
                alt.Tooltip("return:Q", format=".2%"),
                alt.Tooltip("per year:Q", format=".2%"),
                alt.Tooltip("days locked:Q", format=",.0f"),
            ],
        )
    )
    cash = (
        alt.Chart(pl.DataFrame({"x": [benchmark]}).to_pandas())
        .mark_rule(color=INK, strokeDash=[4, 4])
        .encode(x="x:Q")
    )
    cash_label = (
        alt.Chart(pl.DataFrame({"x": [benchmark], "text": [f"cash {benchmark:.1%}"]}).to_pandas())
        .mark_text(align="left", dx=4, dy=-4, color=INK)
        .encode(x="x:Q", text="text:N", y=alt.value(0))
    )
    return _style((bars + cash + cash_label).properties(height=max(120, 28 * len(data))))
