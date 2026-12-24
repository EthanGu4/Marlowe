"""``marlowe focus``: the focused scan of linked markets, beside the broad scan.

It reads the labeled links export and writes only its own Parquet folder, never the market
database, so it runs while ``marlowe scan`` keeps going.
"""

import asyncio
import logging
from contextlib import AsyncExitStack

import typer

from marlowe.cli import app, configure_logging
from marlowe.cli.scanner import http_client
from marlowe.config import Settings, get_settings
from marlowe.ingest.focus import FocusScanner, LinkedMarkets, focus_forever

logger = logging.getLogger("marlowe")


async def _focus(settings: Settings, once: bool) -> None:
    async with AsyncExitStack() as stack:
        kalshi = await stack.enter_async_context(
            http_client(
                settings, settings.kalshi_base_url, settings.focus_kalshi_requests_per_second
            )
        )
        polymarket_rate = settings.focus_polymarket_requests_per_second
        gamma = await stack.enter_async_context(
            http_client(settings, settings.polymarket_gamma_url, polymarket_rate)
        )
        clob = await stack.enter_async_context(
            http_client(settings, settings.polymarket_clob_url, polymarket_rate)
        )
        linked = LinkedMarkets(settings.labeled_links_path, settings.markets_export_path)
        if not linked.refresh() or not linked.market_ids:
            logger.warning(
                "No verified links in %s yet: run `marlowe label` to export them. "
                "Waiting for the file to appear.",
                settings.labeled_links_path,
            )
        await focus_forever(
            FocusScanner(kalshi, gamma, clob),
            linked,
            settings.focus_dir,
            interval_seconds=settings.focus_interval_seconds,
            flush_seconds=settings.focus_flush_seconds,
            refresh_seconds=settings.focus_refresh_seconds,
            max_scans=1 if once else None,
        )


@app.command()
def focus(
    once: bool = typer.Option(False, "--once", help="Run a single focused scan and exit."),
) -> None:
    """Snapshot only the markets in verified links, every focus interval (30 s by default)."""
    settings = get_settings()
    configure_logging(settings.log_level)
    logger.info("Starting focused scan; data in %s", settings.focus_dir.resolve())
    try:
        asyncio.run(_focus(settings, once))
    except KeyboardInterrupt:
        logger.info("Focused scan stopped")
