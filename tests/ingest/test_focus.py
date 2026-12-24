import json
from datetime import UTC, datetime
from pathlib import Path

import httpx
import polars as pl
import pytest

from marlowe.ingest.focus import (
    FocusScanner,
    LinkedMarkets,
    focus_forever,
    focus_market_ids,
    venue_keys,
)
from marlowe.links.pair_relation import PairRelation
from marlowe.market_data import Venue
from marlowe.money import parse_dollars, parse_shares
from marlowe.store.labeled_links import export_labeled_links
from marlowe.store.labels import Label
from tests.fixtures.loader import load_fixture
from tests.ingest.fakes import fake_client, no_sleep

pytestmark = pytest.mark.anyio

KALSHI_MARKETS = load_fixture("kalshi", "markets_by_ticker.json")["markets"]
GAMMA_MARKETS = load_fixture("polymarket", "markets_politics_page1.json")["markets"]
BOOKS = load_fixture("polymarket", "books.json")
TICKERS = [market["ticker"] for market in KALSHI_MARKETS]
CONDITIONS = [market["conditionId"] for market in GAMMA_MARKETS]


def kalshi_api(request: httpx.Request) -> httpx.Response:
    assert request.url.path == "/markets"
    wanted = request.url.params["tickers"].split(",")
    return httpx.Response(
        200, json={"markets": [m for m in KALSHI_MARKETS if m["ticker"] in wanted], "cursor": ""}
    )


def gamma_api(request: httpx.Request) -> httpx.Response:
    """Like the real Gamma API, answers at most 20 markets unless a limit is given."""
    wanted = request.url.params.get_list("condition_ids")
    limit = int(request.url.params.get("limit", "20"))
    found = [m for m in GAMMA_MARKETS if m["conditionId"] in wanted]
    return httpx.Response(200, json=found[:limit])


def clob_api(request: httpx.Request) -> httpx.Response:
    wanted = {item["token_id"] for item in json.loads(request.content)}
    return httpx.Response(200, json=[book for book in BOOKS if book["asset_id"] in wanted])


def _scanner() -> FocusScanner:
    return FocusScanner(fake_client(kalshi_api), fake_client(gamma_api), fake_client(clob_api))


def _label(market_a: str, market_b: str) -> Label:
    return Label(
        market_a,
        market_b,
        "ha",
        "hb",
        PairRelation.EQUIVALENT,
        "human",
        datetime(2026, 12, 23, tzinfo=UTC),
    )


def test_focuses_on_linked_markets_and_the_rest_of_their_events() -> None:
    labels = [_label("kalshi:A", "polymarket:0x1"), _label("kalshi:A", "polymarket:0x2")]
    events = {
        "kalshi:A": "kalshi:NOMINEE",
        "kalshi:B": "kalshi:NOMINEE",  # same event as a linked market: watched too
        "kalshi:C": "kalshi:OTHER",  # unrelated event: left out
        "polymarket:0x1": "polymarket:7",
    }
    ids = focus_market_ids(labels, events)
    # 0x2 is not in the export (closed, or not exported yet) but stays: the scan checks it.
    assert ids == ["kalshi:A", "kalshi:B", "polymarket:0x1", "polymarket:0x2"]
    assert venue_keys(ids, Venue.POLYMARKET) == ["0x1", "0x2"]


async def test_prices_kalshi_markets_from_one_batch_lookup() -> None:
    [amazon, _] = await _scanner().kalshi_snapshots(TICKERS)
    assert amazon.market_id == "kalshi:AMAZONFTC-29DEC31"
    assert amazon.yes_ask is not None
    assert (amazon.yes_ask.price, amazon.yes_ask.size) == (
        parse_dollars("0.46"),
        parse_shares("26.05"),
    )


async def test_skips_kalshi_markets_no_longer_open() -> None:
    closed = [market | {"status": "closed"} for market in KALSHI_MARKETS]
    scanner = FocusScanner(
        fake_client(lambda request: httpx.Response(200, json={"markets": closed})),
        fake_client(gamma_api),
        fake_client(clob_api),
    )
    assert await scanner.kalshi_snapshots(TICKERS) == []


async def test_prices_polymarket_markets_from_their_books() -> None:
    snapshots = await _scanner().polymarket_snapshots(CONDITIONS)
    assert sorted(s.market_id for s in snapshots) == sorted(f"polymarket:{c}" for c in CONDITIONS)
    assert all(s.yes_ask is not None or s.no_ask is not None for s in snapshots)


async def test_asks_gamma_for_every_market_in_a_batch() -> None:
    requests: list[httpx.Request] = []

    def recording(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return gamma_api(request)

    scanner = FocusScanner(fake_client(kalshi_api), fake_client(recording), fake_client(clob_api))
    await scanner.polymarket_snapshots([f"0x{n:064x}" for n in range(30)])
    assert requests[0].url.params["limit"] == "30"


async def test_one_failing_venue_leaves_the_other() -> None:
    scanner = FocusScanner(
        fake_client(lambda request: httpx.Response(500)),
        fake_client(gamma_api),
        fake_client(clob_api),
    )
    ids = [f"kalshi:{TICKERS[0]}", f"polymarket:{CONDITIONS[0]}"]
    assert [s.market_id for s in await scanner.scan(ids)] == [f"polymarket:{CONDITIONS[0]}"]


async def test_buffers_scans_and_writes_them_on_exit(tmp_path: Path) -> None:
    links_path = tmp_path / "labeled_links.parquet"
    export_labeled_links(
        [_label(f"kalshi:{TICKERS[0]}", f"polymarket:{CONDITIONS[0]}")], links_path
    )
    await focus_forever(
        _scanner(),
        LinkedMarkets(links_path, tmp_path / "markets.parquet"),
        tmp_path / "focus",
        interval_seconds=30,
        flush_seconds=3600,  # never reached: everything is written when the loop ends
        refresh_seconds=3600,
        max_scans=3,
        sleep=no_sleep,
    )
    [written] = list((tmp_path / "focus").glob("date=*/*-focus.parquet"))
    frame = pl.read_parquet(written)
    assert frame.height == 6  # two markets, three scans, one file
    assert set(frame["market_id"]) == {f"kalshi:{TICKERS[0]}", f"polymarket:{CONDITIONS[0]}"}


async def test_waits_quietly_until_links_exist(tmp_path: Path) -> None:
    await focus_forever(
        _scanner(),
        LinkedMarkets(tmp_path / "missing.parquet", tmp_path / "markets.parquet"),
        tmp_path / "focus",
        interval_seconds=30,
        flush_seconds=0,
        refresh_seconds=3600,
        max_scans=2,
        sleep=no_sleep,
    )
    assert not (tmp_path / "focus").exists()
