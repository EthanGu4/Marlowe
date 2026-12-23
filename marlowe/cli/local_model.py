"""The free local link finder: judge hand-labeled pairs with a zero-shot NLI model."""

import logging

import typer

from marlowe.cli import app, configure_logging
from marlowe.clock import utc_now
from marlowe.config import get_settings
from marlowe.ml.nli import CrossEncoderNli, judge_pairs
from marlowe.store.db import connect_research
from marlowe.store.labels import load_labels
from marlowe.store.markets import read_market_export
from marlowe.store.model_judgements import ModelJudgement, save_model_judgements

logger = logging.getLogger("marlowe")


@app.command("nli-label")
def nli_label() -> None:
    """Judge every hand-labeled pair with the local NLI model (free; downloads it once).

    Score the result with `marlowe report --finder nli`.
    """
    settings = get_settings()
    configure_logging(settings.log_level)
    markets = {m.id: m for m in read_market_export(settings.markets_export_path, active_only=False)}
    research = connect_research(settings.research_database_path)
    try:
        pairs = [
            (markets[label.market_a], markets[label.market_b])
            for label in load_labels(research)
            if label.market_a in markets and label.market_b in markets
        ]
        if not pairs:
            typer.echo("No hand-labeled pairs to judge yet: run `marlowe label` first.")
            return
        model = CrossEncoderNli(settings.nli_model, settings.nli_batch_size)
        verdicts = judge_pairs(pairs, model, settings.nli_threshold)
        save_model_judgements(
            research,
            model.model_name,
            [
                ModelJudgement(a.id, b.id, a.rules_hash, b.rules_hash, relation, confidence)
                for (a, b), (relation, confidence) in zip(pairs, verdicts, strict=True)
            ],
            utc_now(),
        )
    finally:
        research.close()
    typer.echo(f"Judged {len(pairs)} pairs with {settings.nli_model}.")
