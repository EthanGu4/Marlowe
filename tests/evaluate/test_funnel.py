import polars as pl

from marlowe.evaluate.funnel import funnel

VIOLATIONS = pl.DataFrame(
    {
        "link_id": ["a", "b", "c", "d"],
        "max_net_edge_per_share": [-500, 2_000, 30_000, 25_000],
        "flagged_scans": [0, 0, 3, 1],
    }
)
TRADES = pl.DataFrame({"subject_id": ["c", "d"], "status": ["open", "gone"]})


def test_each_stage_is_a_subset_of_the_last() -> None:
    stages = funnel(VIOLATIONS, TRADES)
    assert [(stage.stage, stage.episodes) for stage in stages] == [
        ("seen", 4),
        ("after fees", 3),
        ("tradable", 2),
        ("entered", 1),
        ("open", 1),
    ]
