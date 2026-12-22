"""Command-line entry point.

``scan`` and ``check`` own the market database. ``candidates`` and the commands after it are
research steps: they read the scanner's markets export and write only the research database,
so they run while the scanner keeps going.
"""

import asyncio
import logging
import time
from contextlib import AsyncExitStack
from datetime import timedelta
from fractions import Fraction

import duckdb
import typer

from marlowe.clock import utc_now
from marlowe.config import Settings, get_settings
from marlowe.ingest.http_client import JsonClient
from marlowe.ingest.kalshi import KalshiSource
from marlowe.ingest.polymarket import PolymarketSource
from marlowe.ingest.snapshot import run_scan, scan_forever
from marlowe.ingest.source import MarketSource
from marlowe.labeling.sample import label_queue
from marlowe.labeling.session import run_labeling
from marlowe.links.candidates import CandidateFilter, find_candidates
from marlowe.links.embed import SentenceTransformerEncoder, embed_markets
from marlowe.links.llm_client import AnthropicBatchClient
from marlowe.links.llm_cost import TokenPrices
from marlowe.links.llm_label import LlmPlan, run_llm_labeling
from marlowe.money import format_dollars, parse_dollars, parse_shares
from marlowe.pipeline import StructuralLinks, check_new_scans
from marlowe.store.candidates import load_candidates, replace_candidates
from marlowe.store.db import connect, connect_research
from marlowe.store.labels import load_labels, save_label
from marlowe.store.llm import committed_spend
from marlowe.store.markets import export_markets, read_market_export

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


@app.command()
def candidates() -> None:
    """Find candidate pairs for the link finder: similar markets in different events.

    Embeds every active market (only new or changed ones after the first run, which takes
    about half an hour on a laptop CPU) and rebuilds the research database's candidate queue.
    """
    settings = get_settings()
    _configure_logging(settings.log_level)
    markets = read_market_export(settings.markets_export_path, active_only=True)
    encoder = SentenceTransformerEncoder(settings.embedding_model, settings.embedding_batch_size)
    embeddings = embed_markets(markets, encoder, settings.embeddings_path)
    rules = CandidateFilter(
        neighbors=settings.candidate_neighbors,
        min_similarity=settings.candidate_min_similarity,
        max_close_gap=timedelta(days=settings.candidate_max_close_gap_days),
        category_groups=settings.candidate_category_groups,
    )
    pairs = find_candidates(markets, embeddings, rules)
    research = connect_research(settings.research_database_path)
    try:
        replace_candidates(research, pairs, utc_now())
    finally:
        research.close()
    cross_venue = sum(pair.cross_venue for pair in pairs)
    logger.info(
        "Candidates: %d pairs from %d markets (%d cross-venue)",
        len(pairs),
        len(markets),
        cross_venue,
    )


@app.command()
def label() -> None:
    """Hand-label candidate pairs in the terminal: the answer key for the link finder.

    Shows one pair at a time with both markets' full rules. Quit any time with q; the next
    run continues the same sample until the target number of labels exists.
    """
    settings = get_settings()
    _configure_logging(settings.log_level)
    markets = {m.id: m for m in read_market_export(settings.markets_export_path, active_only=False)}
    research = connect_research(settings.research_database_path)
    try:
        labeled = {(row.market_a, row.market_b) for row in load_labels(research)}
        queue = label_queue(
            load_candidates(research, limit=settings.label_pool_size),
            labeled,
            pool_size=settings.label_pool_size,
            target=settings.label_target,
            seed=settings.label_seed,
        )
        if not queue:
            typer.echo(f"Nothing to label: {len(labeled)} labels already, or no candidates yet.")
            return
        saved = run_labeling(
            queue,
            markets,
            ask=lambda prompt: typer.prompt(
                prompt, prompt_suffix=" ", default="", show_default=False
            ),
            show=typer.echo,
            save=lambda new_label: save_label(research, new_label),
            now=utc_now,
        )
    finally:
        research.close()
    typer.echo(f"Saved {saved} labels ({len(labeled) + saved} in total).")


def _llm_plan(settings: Settings) -> LlmPlan:
    return LlmPlan(
        model=settings.llm_model,
        effort=settings.llm_effort,
        max_tokens=settings.llm_max_tokens,
        batch_size=settings.llm_batch_size,
        overhead_tokens=settings.llm_request_overhead_tokens,
        poll_seconds=settings.llm_poll_seconds,
        budget=parse_dollars(str(settings.llm_budget_dollars)),
        prices=TokenPrices(
            input=Fraction(settings.llm_input_dollars_per_mtok),
            output=Fraction(settings.llm_output_dollars_per_mtok),
            cache_write=Fraction(settings.llm_cache_write_dollars_per_mtok),
            cache_read=Fraction(settings.llm_cache_read_dollars_per_mtok),
            batch_factor=Fraction(settings.llm_batch_price_factor),
        ),
    )


@app.command("llm-label")
def llm_label(
    limit: int = typer.Option(50, "--limit", min=0, help="Most new pairs to send this run."),
) -> None:
    """Ask Claude to judge candidate pairs, front of the queue first, within the budget.

    Costs real money: every run stops before total recorded spend could pass
    MARLOWE_LLM_BUDGET_DOLLARS. Waits for each batch (usually minutes, at most 24 hours);
    if interrupted, the next run collects what was already sent.
    """
    settings = get_settings()
    _configure_logging(settings.log_level)
    plan = _llm_plan(settings)
    markets = {m.id: m for m in read_market_export(settings.markets_export_path, active_only=False)}
    key = settings.anthropic_api_key
    client = AnthropicBatchClient(key.get_secret_value() if key else None)
    research = connect_research(settings.research_database_path)
    try:
        summary = run_llm_labeling(
            research, load_candidates(research), markets, client, plan, limit=limit
        )
        spent = committed_spend(research)
    finally:
        research.close()
    typer.echo(
        f"Sent {summary.sent} pairs, stored {summary.collected} answers; "
        f"spent {format_dollars(spent)} of {format_dollars(plan.budget)}"
        + (" (budget reached)" if summary.stopped_by_budget else "")
    )


if __name__ == "__main__":
    app()
