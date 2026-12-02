"""The detector's score on the planted month, as /evals shows it (evals/check_detector.py). No model calls."""

from evals.check_detector import score
from tools.db import db


def test_jan_2020_flags_all_20_planted_and_nothing_else():
    jan = score(db.cursor())["planted_month"]
    assert jan["month"] == "2020-01"
    assert (jan["planted"], jan["true_positives"], jan["false_positives"], jan["missed"]) == (20, 20, 0, 0)
    assert jan["precision"] == jan["recall"] == 1.0
