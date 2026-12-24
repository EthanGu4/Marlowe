"""Research commands: build the candidate queue, hand-label pairs, and score link finders.

They read markets from the scanner's Parquet export and write only the research database, so
they never wait on, or block, a running scanner.
"""

import logging
from datetime import timedelta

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
from marlowe.store.candidates import load_candidates, replace_candidates
from marlowe.store.db import connect_research
from marlowe.store.labeled_links import export_labeled_links
from marlowe.store.labels import load_labels, save_label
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


@app.command()
def report(
    model: str = typer.Option(
        None, "--model", help="Which model's judgements to score (default: the NLI baseline)."
    ),
) -> None:
    """Print a link finder's precision and recall against the hand labels."""
    settings = get_settings()
    configure_logging(settings.log_level)
    model = model or settings.nli_model
    research = connect_research(settings.research_database_path)
    try:
        labels = load_labels(research)
        judgements = load_model_judgements(research, model)
    finally:
        research.close()
    scores = [score_finder(labels, judgements, t) for t in settings.report_thresholds]
    typer.echo(finder_report(scores, confusion(labels, judgements), model=model))
