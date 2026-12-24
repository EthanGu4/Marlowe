from datetime import UTC, datetime
from pathlib import Path

from marlowe.market_data import HistoryQuote, Venue
from marlowe.money import parse_dollars
from marlowe.store.history import (
    finished_series,
    history_markets_path,
    read_history_markets,
    read_history_quotes,
    write_series_history,
)
from tests.factories import make_market

TS = datetime(2026, 12, 23, 5, tzinfo=UTC)


def test_series_history_round_trips(tmp_path: Path) -> None:
    market = make_market(id="kalshi:A", status="finalized", result="yes")
    quote = HistoryQuote("kalshi:A", TS, parse_dollars("0.40"), None)
    write_series_history(tmp_path, Venue.KALSHI, "KXA", [market], [quote])
    assert read_history_markets(tmp_path) == [market]
    quotes = read_history_quotes(tmp_path)
    assert quotes.to_dicts() == [
        {"market_id": "kalshi:A", "ts": TS.replace(tzinfo=None), "bid": 400_000, "ask": None}
    ]


def test_a_series_with_nothing_settled_is_still_marked_done(tmp_path: Path) -> None:
    write_series_history(tmp_path, Venue.KALSHI, "KXEMPTY", [], [])
    assert history_markets_path(tmp_path, Venue.KALSHI, "KXEMPTY").exists()
    assert finished_series(tmp_path, Venue.KALSHI) == {"KXEMPTY"}
    assert read_history_markets(tmp_path) == []


def test_an_empty_dataset_reads_as_empty(tmp_path: Path) -> None:
    assert read_history_markets(tmp_path) == []
    assert read_history_quotes(tmp_path).is_empty()
