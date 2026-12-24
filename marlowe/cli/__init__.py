"""Command-line entry point: ``marlowe <command>``.

``scan`` and ``check`` own the market database (see ``scanner``). ``focus`` polls linked
markets, ``coherence`` backfills fair prices and ``history`` downloads settled markets
beside it, none of them touching the database.
``candidates``, ``label``, ``relabel`` and ``report`` are research steps (see ``research``):
they read the scanner's markets export and write only the research database, so they run
while the scanner keeps going.
"""

import logging
import time

import typer

app = typer.Typer(help="Build and study a graph of linked prediction markets.")
logger = logging.getLogger("marlowe")


@app.callback()
def main() -> None:
    """Marlowe reads public market data only; it never places orders."""


def configure_logging(level: str) -> None:
    """UTC timestamps, one line per event; HTTP clients only when something goes wrong."""
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%SZ",
    )
    logging.Formatter.converter = time.gmtime  # log timestamps in UTC, like everything else
    # One line per request is too noisy (httpx2 is the HTTP client of the model downloads).
    for name in ("httpx", "httpx2"):
        logging.getLogger(name).setLevel(logging.WARNING)


# Imported for their side effect: each module registers its commands on ``app``.
from marlowe.cli import coherence, focus, history, local_model, research, scanner  # noqa: E402

__all__ = [
    "app",
    "coherence",
    "configure_logging",
    "focus",
    "history",
    "local_model",
    "research",
    "scanner",
]
