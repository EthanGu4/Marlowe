from datetime import datetime, timedelta

import polars as pl

from marlowe.app.charts import bundle_cost_history, split_at_gaps

# Naive, as price_history returns scan times read from file paths (always UTC).
T0 = datetime(2026, 12, 23, 19, 0)  # noqa: DTZ001


def _history(minutes: list[int], market: str, yes: list[float], no: list[float]) -> pl.DataFrame:
    return pl.DataFrame(
        {
            "scan_ts": [T0 + timedelta(minutes=m) for m in minutes],
            "market_id": [market] * len(minutes),
            "yes_ask": yes,
            "no_ask": no,
        }
    )


def test_a_silence_longer_than_the_scan_gap_starts_a_new_run() -> None:
    frame = _history([0, 5, 10, 300, 305], "K", [0.5] * 5, [0.5] * 5)
    assert split_at_gaps(frame)["run"].to_list() == [0, 0, 0, 1, 1]


def test_runs_are_counted_per_market() -> None:
    frame = pl.concat(
        [
            _history([0, 300], "K", [0.5, 0.5], [0.5, 0.5]),
            _history([0, 5], "P", [0.4] * 2, [0.6] * 2),
        ]
    )
    runs = split_at_gaps(frame, by=["market_id"])
    assert runs.filter(pl.col("market_id") == "P")["run"].to_list() == [0, 0]
    assert runs.filter(pl.col("market_id") == "K")["run"].to_list() == [0, 1]


def test_bundle_cost_adds_each_legs_ask_in_scans_where_all_are_quoted() -> None:
    history = pl.concat(
        [
            _history([0, 5, 10], "K", [0.62, 0.62, 0.64], [0.39, None, 0.37]),  # type: ignore[list-item]
            _history([0, 5, 10], "P", [0.57, 0.57, 0.60], [0.44, 0.44, 0.41]),
        ]
    )
    costs = bundle_cost_history(history, [("P", "yes"), ("K", "no")])
    assert costs["cost"].round(4).to_list() == [0.96, 0.97]  # the 5-minute scan lacks K's No
