"""Scanner commands: ``marlowe scan`` and ``marlowe check``, which own the market database."""

import asyncio
import logging
from contextlib import AsyncExitStack

import duckdb
import typer

from marlowe.cli import app, configure_logging
from marlowe.clock import utc_now
from marlowe.config import Settings, get_settings
from marlowe.graph.build import build_graph
from marlowe.graph.history import update_fair_prices
from marlowe.ingest.http_client import JsonClient
from marlowe.ingest.kalshi import KalshiSource
from marlowe.ingest.polymarket import PolymarketSource
from marlowe.ingest.results import fetch_results
from marlowe.ingest.snapshot import run_scan, scan_forever
from marlowe.ingest.source import MarketSource
from marlowe.money import parse_dollars, parse_shares
from marlowe.pipeline import StructuralLinks, check_new_scans, refresh_labeled_links
from marlowe.store.db import connect
from marlowe.store.desk import markets_awaiting_results
from marlowe.store.labeled_links import read_labeled_links
from marlowe.store.markets import export_markets, load_markets, record_results
from marlowe.store.reports import ReportPaths, export_reports

logger = logging.getLogger("marlowe")


def http_client(settings: Settings, base_url: str, requests_per_second: float) -> JsonClient:
    """A venue client with the shared timeout and retry settings."""
    return JsonClient(
        base_url,
        requests_per_second=requests_per_second,
        timeout_seconds=settings.http_timeout_seconds,
        max_retries=settings.http_max_retries,
        backoff_base_seconds=settings.http_backoff_base_seconds,
        backoff_max_seconds=settings.http_backoff_max_seconds,
    )


def _run_checks(
    connection: duckdb.DuckDBPyConnection, settings: Settings, links: StructuralLinks
) -> None:
    """Export markets, refresh links, check every unchecked scan, then price the newest scans."""
    export_markets(connection, settings.markets_export_path)
    check_new_scans(
        connection,
        settings.snapshots_dir,
        links.refresh(connection),
        refresh_labeled_links(connection, settings.labeled_links_path),
        buffer=parse_dollars(str(settings.flag_buffer_dollars)),
        min_size=parse_shares(str(settings.flag_min_shares)),
    )
    export_reports(connection, ReportPaths.under(settings.reports_dir))
    graph = build_graph(
        load_markets(connection, active_only=True), read_labeled_links(settings.labeled_links_path)
    )
    update_fair_prices(
        graph, settings.snapshots_dir, settings.fair_dir, limit=settings.coherence_scans_per_cycle
    )


async def _record_results(
    connection: duckdb.DuckDBPyConnection, *, kalshi: JsonClient, gamma: JsonClient
) -> None:
    """Ask the venues how the closed markets the paper desk holds resolved."""
    waiting = markets_awaiting_results(connection, utc_now())
    if not waiting:
        return
    results = await fetch_results(waiting, kalshi=kalshi, gamma=gamma)
    record_results(connection, results)
    logger.info("Results: %d of %d closed desk markets resolved", len(results), len(waiting))


async def _scan_forever(settings: Settings, once: bool) -> None:
    connection = connect(settings.database_path)
    async with AsyncExitStack() as stack:
        kalshi_client = await stack.enter_async_context(
            http_client(settings, settings.kalshi_base_url, settings.kalshi_requests_per_second)
        )
        gamma = await stack.enter_async_context(
            http_client(
                settings, settings.polymarket_gamma_url, settings.polymarket_requests_per_second
            )
        )
        clob = await stack.enter_async_context(
            http_client(
                settings, settings.polymarket_clob_url, settings.polymarket_requests_per_second
            )
        )
        sources: list[MarketSource] = [
            KalshiSource(
                kalshi_client,
                settings.kalshi_categories,
                settings.kalshi_series_refresh_seconds,
                settings.kalshi_max_event_pages,
            ),
            PolymarketSource(
                gamma, clob, settings.polymarket_tag_ids, settings.polymarket_max_pages_per_tag
            ),
        ]
        links = StructuralLinks()

        async def after_scan() -> None:
            await _record_results(connection, kalshi=kalshi_client, gamma=gamma)
            _run_checks(connection, settings, links)

        if once:
            await run_scan(sources, connection, settings.snapshots_dir)
            await after_scan()
        else:
            await scan_forever(
                sources,
                connection,
                settings.snapshots_dir,
                interval_seconds=settings.scan_interval_seconds,
                after_scan=after_scan,
            )
    connection.close()


@app.command()
def scan(
    once: bool = typer.Option(False, "--once", help="Run a single scan and exit."),
) -> None:
    """Snapshot markets and top-of-book prices from every venue, every scan interval."""
    settings = get_settings()
    configure_logging(settings.log_level)
    logger.info("Starting scan; data in %s", settings.data_dir.resolve())
    try:
        asyncio.run(_scan_forever(settings, once))
    except KeyboardInterrupt:
        logger.info("Scan stopped")


@app.command()
def check() -> None:
    """Find structural links and check every scan on disk not yet checked (backfills history).

    Run it while ``marlowe scan`` is stopped: DuckDB lets only one process write at a time.
    ``marlowe scan`` already runs these checks after every scan.
    """
    settings = get_settings()
    configure_logging(settings.log_level)
    connection = connect(settings.database_path)
    try:
        _run_checks(connection, settings, StructuralLinks())
    finally:
        connection.close()
