from datetime import UTC, datetime
from pathlib import Path

from marlowe.links.pair_relation import PairRelation
from marlowe.store.labeled_links import export_labeled_links, read_labeled_links
from marlowe.store.labels import Label

TS = datetime(2026, 12, 23, 20, 0, tzinfo=UTC)
LINKED = Label("kalshi:K", "polymarket:P", "ha", "hb", PairRelation.EQUIVALENT, "human", TS)
UNLINKED = Label("kalshi:J", "polymarket:Q", "hc", "hd", PairRelation.NONE, "human", TS)


def test_export_keeps_only_labels_that_claim_a_link(tmp_path: Path) -> None:
    path = tmp_path / "labeled_links.parquet"
    assert export_labeled_links([LINKED, UNLINKED], path)
    assert read_labeled_links(path) == [LINKED]


def test_nothing_exported_yet_reads_as_no_links(tmp_path: Path) -> None:
    assert read_labeled_links(tmp_path / "missing.parquet") == []
