"""Plain-text report of the link finder's quality, for ``marlowe report``."""

from collections import Counter
from collections.abc import Sequence

from marlowe.evaluate.finder import FinderScore, Rate
from marlowe.links.pair_relation import PairRelation


def _rate(rate: Rate) -> str:
    if rate.value is None or rate.interval is None:
        return "n/a (no cases)"
    low, high = rate.interval
    return f"{rate.value:6.1%}  ({rate.hits}/{rate.trials}, 95% CI {low:.0%} to {high:.0%})"


def finder_report(
    scores: Sequence[FinderScore],
    matrix: Counter[tuple[PairRelation, PairRelation]],
    *,
    model: str,
    prompt_version: str,
) -> str:
    """Precision and recall per threshold, then the raw confusion counts."""
    if not scores or scores[0].scored_pairs == 0:
        return (
            "Link finder: no pairs have both a hand label and a judgement yet.\n"
            "Run `marlowe label`, then `marlowe llm-label` or `marlowe nli-label`."
        )
    lines = [
        f"Link finder ({model}, prompt {prompt_version}) on {scores[0].scored_pairs} "
        "hand-labeled pairs",
        "",
    ]
    for score in scores:
        lines.append(f"Confidence >= {score.threshold:.2f}")
        lines.append(f"  precision {_rate(score.precision)}")
        lines.append(f"  recall    {_rate(score.recall)}")
    lines += ["", "Hand label -> finder answer (before threshold and evidence checks)"]
    for (human, llm), count in sorted(matrix.items(), key=lambda item: (item[0][0], item[0][1])):
        lines.append(f"  {human:<12} -> {llm:<12} {count:4d}")
    return "\n".join(lines)
