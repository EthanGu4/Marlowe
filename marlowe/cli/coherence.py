"""``marlowe coherence``: fair prices for every broad scan on disk not yet priced.

It reads only the scanner's exports and snapshot files and writes its own folder, so it runs
while ``marlowe scan`` keeps going. The scanner already prices the newest scans each cycle;
this command fills in the rest of the history.
"""

import logging

import typer

from marlowe.cli import app, configure_logging
from marlowe.config import get_settings
from marlowe.graph.build import build_graph
from marlowe.graph.history import update_fair_prices
from marlowe.store.labeled_links import read_labeled_links
from marlowe.store.markets import read_market_export

logger = logging.getLogger("marlowe")


@app.command()
def coherence() -> None:
    """Run the coherence engine on every scan without fair prices yet (backfills history)."""
    settings = get_settings()
    configure_logging(settings.log_level)
    graph = build_graph(
        read_market_export(settings.markets_export_path, active_only=True),
        read_labeled_links(settings.labeled_links_path),
    )
    priced = update_fair_prices(graph, settings.snapshots_dir, settings.fair_dir, limit=None)
    typer.echo(f"Priced {priced} scans; fair prices are in {settings.fair_dir}")
