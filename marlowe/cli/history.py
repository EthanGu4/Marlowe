"""``marlowe history``: download settled Kalshi markets and their hourly quotes.

It reads only the scanner's markets export (to know which series are alive) and writes only
``data/history/``, so it runs beside both scanners on its own small request budget. It is
resumable: a series already on disk is skipped, so stopping and restarting loses at most the
series in progress.
"""

import asyncio
import logging
from datetime import timedelta

import typer
from pydantic import ValidationError

from marlowe.cli import app, configure_logging
from marlowe.cli.scanner import http_client
from marlowe.clock import utc_now
from marlowe.config import Settings, get_settings
from marlowe.ingest.http_client import ApiError
from marlowe.ingest.kalshi import fetch_tracked_series
from marlowe.ingest.kalshi_history import active_series, fetch_series_history
from marlowe.market_data import Venue
from marlowe.store.history import finished_series, write_series_history
from marlowe.store.markets import read_market_events

logger = logging.getLogger("marlowe")
PROGRESS_EVERY = 25  # series between progress lines


def _kalshi_event_tickers(settings: Settings) -> list[str]:
    prefix = f"{Venue.KALSHI}:"
    events = read_market_events(settings.markets_export_path).values()
    return [event.removeprefix(prefix) for event in events if event.startswith(prefix)]


async def _download(settings: Settings, limit: int | None) -> tuple[int, int]:
    """Fetch every live series not yet on disk; returns (series stored, series failed)."""
    since = utc_now() - timedelta(days=settings.history_days)
    window = timedelta(days=settings.history_window_days)
    rate = settings.history_kalshi_requests_per_second
    async with http_client(settings, settings.kalshi_base_url, rate) as client:
        tracked = await fetch_tracked_series(client, settings.kalshi_categories)
        done = finished_series(settings.history_dir, Venue.KALSHI)
        todo = [s for s in active_series(tracked, _kalshi_event_tickers(settings)) if s not in done]
        todo = todo[:limit] if limit is not None else todo
        logger.info("History: %d series to fetch (%d already on disk)", len(todo), len(done))
        stored = failed = 0
        for count, ticker in enumerate(todo, start=1):
            try:
                history = await fetch_series_history(
                    client,
                    tracked[ticker],
                    since=since,
                    window=window,
                    max_events=settings.history_events_per_series,
                )
            except (ApiError, ValidationError) as error:
                logger.warning("History: series %s skipped, retried next run: %s", ticker, error)
                failed += 1
                continue
            write_series_history(
                settings.history_dir, Venue.KALSHI, ticker, history.markets, history.quotes
            )
            stored += 1
            if count % PROGRESS_EVERY == 0:
                logger.info("History: %d of %d series done", count, len(todo))
        return stored, failed


@app.command()
def history(
    limit: int | None = typer.Option(None, help="Fetch at most this many series, then stop."),
) -> None:
    """Download settled markets and hourly quotes for every live Kalshi series (resumable)."""
    settings = get_settings()
    configure_logging(settings.log_level)
    stored, failed = asyncio.run(_download(settings, limit))
    typer.echo(f"Stored {stored} series ({failed} failed); history is in {settings.history_dir}")
