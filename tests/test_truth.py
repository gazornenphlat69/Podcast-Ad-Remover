"""The ground-truth framework: scoring and the regression gate. The real labelled episodes are yours to add
(tests/truth_cases/*.json); these tests only check the arithmetic and the gate."""
from pathlib import Path

from podcast_cleaner import truth

CASES = Path(__file__).parent / "truth_cases"


def test_perfect_detection_scores_full_marks():
    s = truth.score([(300, 360), (1000, 1040)], [(300, 360), (1000, 1040)])
    assert s["recall"] == 1.0 and s["precision"] == 1.0 and s["wrong_seconds"] == 0


def test_a_missed_ad_lowers_recall_and_a_wrong_cut_lowers_precision():
    missed = truth.score([(300, 360)], [(300, 360), (1000, 1040)])
    assert missed["recall"] == round(60 / 100, 3) and missed["missed_seconds"] == 40
    wrong = truth.score([(300, 360), (500, 530)], [(300, 360)])
    assert wrong["precision"] == round(60 / 90, 3) and wrong["wrong_seconds"] == 30


def test_overlapping_detections_are_not_counted_twice():
    s = truth.score([(300, 340), (330, 360)], [(300, 360)])
    assert s["cut_seconds"] == 60 and s["recall"] == 1.0


def test_cases_load_and_the_gate_flags_real_drops_only():
    cases = truth.load_cases(CASES)
    assert cases and cases[0]["ads"] == [(300.0, 360.0), (1000.0, 1040.0)]
    base = {"recall": 0.9, "precision": 0.8}
    assert truth.regressed({"recall": 0.91, "precision": 0.79}, base) == []          # within 2 points
    assert truth.regressed({"recall": 0.8, "precision": 0.8}, base) == ["recall"]
    assert truth.regressed({"recall": 0.9, "precision": 0.7}, base) == ["precision"]
