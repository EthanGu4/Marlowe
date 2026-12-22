from collections import Counter

from marlowe.evaluate.finder import FinderScore, Rate
from marlowe.evaluate.report import finder_report
from marlowe.links.pair_relation import PairRelation


def test_report_shows_rates_with_intervals_and_the_confusion_counts() -> None:
    scores = [FinderScore(0.7, 10, precision=Rate(4, 5), recall=Rate(4, 8))]
    matrix = Counter({(PairRelation.A_IMPLIES_B, PairRelation.A_IMPLIES_B): 4})
    text = finder_report(scores, matrix, model="claude-opus-5-5", prompt_version="v1")
    assert "on 10 hand-labeled pairs" in text
    assert "precision  80.0%  (4/5, 95% CI" in text
    assert "recall     50.0%  (4/8" in text
    assert "a_implies_b  -> a_implies_b     4" in text


def test_report_explains_when_there_is_nothing_to_score() -> None:
    text = finder_report(
        [FinderScore(0.7, 0, Rate(0, 0), Rate(0, 0))], Counter(), model="m", prompt_version="v1"
    )
    assert "marlowe label" in text


def test_a_rate_without_cases_says_so() -> None:
    scores = [FinderScore(0.9, 3, precision=Rate(0, 0), recall=Rate(0, 2))]
    text = finder_report(scores, Counter(), model="m", prompt_version="v1")
    assert "precision n/a (no cases)" in text
