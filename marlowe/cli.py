"""Command-line entry point: ``marlowe scan`` and ``marlowe check``.

Later stages (label, report) join here as they are built.
"""

import asyncio
import logging
import time
from contextlib import AsyncExitStack

import duckdb
import typer

from marlowe.config import Settings, get_settings
from marlowe.ingest.http_client import JsonClient
from marlowe.ingest.kalshi import KalshiSource
from marlowe.ingest.polymarket import PolymarketSource
from marlowe.ingest.snapshot import run_scan, scan_forever
from marlowe.ingest.source import MarketSource
from marlowe.money import parse_dollars, parse_shares
from marlowe.pipeline import StructuralLinks, check_new_scans
from marlowe.store.db import connect
from marlowe.store.markets import export_markets

app = typer.Typer(help="Find and measure mispricings between linked prediction markets.")
logger = logging.getLogger("marlowe")


@app.callback()
def main() -> None:
    """Marlowe reads public market data only; it never places orders."""


def _configure_logging(level: str) -> None:
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%SZ",
    )
    logging.Formatter.converter = time.gmtime  # log timestamps in UTC, like everything else
    # One line per request is too noisy (httpx2 is the HTTP client of the model downloads).
    for name in ("httpx", "httpx2"):
        logging.getLogger(name).setLevel(logging.WARNING)


def _client(settings: Settings, base_url: str, requests_per_second: float) -> JsonClient:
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
    """Export the markets table, refresh structural links, then check every unchecked scan."""
    export_markets(connection, settings.markets_export_path)
    check_new_scans(
        connection,
        settings.snapshots_dir,
        links.refresh(connection),
        buffer=parse_dollars(str(settings.flag_buffer_dollars)),
        min_size=parse_shares(str(settings.flag_min_shares)),
    )


async def _scan_forever(settings: Settings, once: bool) -> None:
    connection = connect(settings.database_path)
    async with AsyncExitStack() as stack:
        kalshi_client = await stack.enter_async_context(
            _client(settings, settings.kalshi_base_url, settings.kalshi_requests_per_second)
        )
        gamma = await stack.enter_async_context(
            _client(
                settings, settings.polymarket_gamma_url, settings.polymarket_requests_per_second
            )
        )
        clob = await stack.enter_async_context(
            _client(settings, settings.polymarket_clob_url, settings.polymarket_requests_per_second)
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

        def after_scan() -> None:
            _run_checks(connection, settings, links)

        if once:
            await run_scan(sources, connection, settings.snapshots_dir)
            after_scan()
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
    _configure_logging(settings.log_level)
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
    _configure_logging(settings.log_level)
    connection = connect(settings.database_path)
    try:
        _run_checks(connection, settings, StructuralLinks())
    finally:
        connection.close()


if __name__ == "__main__":
    app()
