"""Research commands: build the candidate queue, hand-label pairs, and ask the LLM.

They read markets from the scanner's Parquet export and write only the research database, so
they never wait on, or block, a running scanner.
"""

import logging
from datetime import timedelta
from fractions import Fraction

import duckdb
import typer

from marlowe.cli import app, configure_logging
from marlowe.clock import utc_now
from marlowe.config import Settings, get_settings
from marlowe.evaluate.finder import confusion, score_finder
from marlowe.evaluate.report import finder_report
from marlowe.labeling.relabel import matching_labels, run_relabeling
from marlowe.labeling.sample import label_queue
from marlowe.labeling.session import run_labeling
from marlowe.links.candidates import CandidateFilter, find_candidates
from marlowe.links.embed import SentenceTransformerEncoder, embed_markets
from marlowe.links.llm_client import AnthropicBatchClient
from marlowe.links.llm_cost import TokenPrices
from marlowe.links.llm_label import LlmPlan, run_llm_labeling
from marlowe.links.llm_prompt import PROMPT_VERSION
from marlowe.money import format_dollars, parse_dollars
from marlowe.store.candidates import load_candidates, replace_candidates
from marlowe.store.db import connect_research
from marlowe.store.labeled_links import export_labeled_links
from marlowe.store.labels import load_labels, save_label
from marlowe.store.llm import committed_spend, load_judgements
from marlowe.store.markets import read_market_export
from marlowe.store.model_judgements import load_model_judgements

logger = logging.getLogger("marlowe")


@app.command()
def candidates() -> None:
    """Find candidate pairs for the link finder: similar markets in different events.

    Embeds every active market (only new or changed ones after the first run, which takes
    about half an hour on a laptop CPU) and rebuilds the research database's candidate queue.
    """
    settings = get_settings()
    configure_logging(settings.log_level)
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


def _export_link_labels(research: duckdb.DuckDBPyConnection, settings: Settings) -> None:
    """Hand the current link labels to the scanner, whose checks price them next cycle."""
    labels = load_labels(research)
    if export_labeled_links(labels, settings.labeled_links_path):
        links = sum(label.relation.is_link for label in labels)
        typer.echo(f"Exported {links} linked pairs for the scanner's price checks.")


@app.command()
def label() -> None:
    """Hand-label candidate pairs in the terminal: the answer key for the link finder.

    Shows one pair at a time with both markets' full rules. Quit any time with q; the next
    run continues the same sample until the target number of labels exists.
    """
    settings = get_settings()
    configure_logging(settings.log_level)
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
            _export_link_labels(research, settings)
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
        _export_link_labels(research, settings)
    finally:
        research.close()
    typer.echo(f"Saved {saved} labels ({len(labeled) + saved} in total).")


@app.command()
def relabel(
    text: str = typer.Argument(..., help="Words from either market's event, question or outcome."),
) -> None:
    """Correct hand labels: show each labeled pair mentioning TEXT and answer it again.

    Enter keeps the earlier answer; a new key replaces it, noting what it replaced.
    """
    settings = get_settings()
    configure_logging(settings.log_level)
    markets = {m.id: m for m in read_market_export(settings.markets_export_path, active_only=False)}
    research = connect_research(settings.research_database_path)
    try:
        found = matching_labels(load_labels(research), markets, text)
        if not found:
            typer.echo(f"No labeled pair mentions {text!r}.")
            return
        changed = run_relabeling(
            found,
            markets,
            ask=lambda prompt: typer.prompt(
                prompt, prompt_suffix=" ", default="", show_default=False
            ),
            show=typer.echo,
            save=lambda new_label: save_label(research, new_label),
            now=utc_now,
        )
        _export_link_labels(research, settings)
    finally:
        research.close()
    typer.echo(f"Changed {changed} of {len(found)} labels shown.")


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
    configure_logging(settings.log_level)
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


@app.command()
def report(
    finder: str = typer.Option("llm", "--finder", help="Which finder to score: llm or nli."),
) -> None:
    """Print a link finder's precision and recall against the hand labels."""
    if finder not in ("llm", "nli"):
        raise typer.BadParameter("--finder must be llm or nli")
    settings = get_settings()
    configure_logging(settings.log_level)
    research = connect_research(settings.research_database_path)
    try:
        labels = load_labels(research)
        if finder == "nli":
            model, version = settings.nli_model, "zero-shot"
            judgements = load_model_judgements(research, model)
        else:
            model, version = settings.llm_model, PROMPT_VERSION
            judgements = load_judgements(research, model, version)
        spent = committed_spend(research)
    finally:
        research.close()
    scores = [score_finder(labels, judgements, t) for t in settings.report_thresholds]
    typer.echo(
        finder_report(scores, confusion(labels, judgements), model=model, prompt_version=version)
    )
    if finder == "llm":
        budget = format_dollars(parse_dollars(str(settings.llm_budget_dollars)))
        typer.echo(f"\nLLM spend so far: {format_dollars(spent)} of {budget}")
