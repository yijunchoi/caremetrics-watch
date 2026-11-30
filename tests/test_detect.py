"""detect.py against the answer key in evals/planted.json. Plain SQL on data/hospital.duckdb, no model.

    uv run pytest tests/test_detect.py
"""

import pytest

from detect import (SMALLEST_GROUP, break_down, detect, explaining_segments, month_words, monthly_visits, review_months,
                    same_changes, z_score_sql)
from evals.check_detect import MIN_CAUSE_SHARE, change_in, planted, rows
from tools.db import db

CAUSED = [key for key, change in planted.items() if change["cause"]]


def name(key):  # the test's id, e.g. "visit_type/emergency"
    return f"{key[0]}/{key[1]}"


@pytest.mark.parametrize("key", planted, ids=name)
def test_planted_change_is_flagged_in_its_direction(key):
    row = rows.get(key)
    assert row is not None, "not a group detect() knows"
    assert abs(row["z"]) > 3
    assert (row["z"] > 0) == (planted[key]["direction"] == "up")


def test_no_unplanted_group_moves_more_than_3_sd():
    # A chance flag between 2 and 3 SD is allowed; more than 3 would be a change we didn't plant
    assert [key for key, row in rows.items() if key not in planted and abs(row["z"]) > 3] == []


@pytest.mark.parametrize("key", CAUSED, ids=name)
def test_planted_cause_holds_at_least_half_of_the_change(key):
    dimension, group = key
    share = change_in({dimension: group, **planted[key]["cause"]}) / change_in({dimension: group})
    assert share >= MIN_CAUSE_SHARE


@pytest.mark.parametrize("key", CAUSED, ids=name)
def test_break_down_finds_the_planted_cause(key):
    with db.cursor() as cursor:
        found = explaining_segments(break_down(cursor, *key))
    assert set(planted[key]["cause"].items()) <= found


def test_break_down_leaves_out_segments_under_11_patients():
    with db.cursor() as cursor:
        result = break_down(cursor, "diagnosis", "Acute bronchitis (disorder)")
    for segments in result["breakdowns"].values():
        for s in segments:
            for patients in (s["patients_latest"], s["patients_before"]):
                assert patients == 0 or patients >= SMALLEST_GROUP


def test_same_change_needs_each_group_to_hold_half_of_the_other():
    flagged = [key for key, row in rows.items() if row["flagged"]]
    with db.cursor() as cursor:
        pairs = same_changes({key: break_down(cursor, *key) for key in flagged})
    assert pairs == {
        frozenset({("visit_type", "outpatient"), ("insurer", "NO_INSURANCE")}),
        frozenset({("diagnosis", "Chronic congestive heart failure (disorder)"), ("visit_type", "inpatient")}),
        frozenset({("age_band", "18-34"), ("insurer", "Humana")}),
    }
    # 80+ explains the emergency rise, but emergency is only a third of the 80+ rise: not the same change
    assert frozenset({("visit_type", "emergency"), ("age_band", "80+")}) not in pairs


# --- Reviewing another month: the month and the 12 before it, never the months after ---

def test_review_months_are_the_ones_with_12_months_before_them():
    with db.cursor() as cursor:
        months = review_months(cursor)
    assert months[0] == "2019-02" and months[-1] == "2020-01" and len(months) == 12


def test_an_earlier_month_uses_no_later_data():
    with db.cursor() as cursor:
        rows = {(r["dimension"], r["group"]): r for r in detect(cursor, "2019-12")}
        trend = monthly_visits(cursor, "visit_type", "emergency", "2019-12")
        result = break_down(cursor, "visit_type", "emergency", "2019-12")
    assert trend[-1][0] == "2019-12-01"  # the trend ends at the month under review
    assert rows[("visit_type", "emergency")]["latest"] == trend[-1][1] == result["latest"]
    # The changes planted in Jan 2020 don't show up a month early
    assert all(abs(rows[key]["z"]) < 5 for key in planted if key in rows)


def test_month_words_cross_the_new_year():
    assert month_words("2020-01") == {"month": "Jan 2020", "previous": "Dec 2019", "start": "2020-01-01",
                                      "next_start": "2020-02-01", "year_before": "2019-01-01"}
    assert month_words("2019-12")["next_start"] == "2020-01-01"


@pytest.mark.parametrize("month", ["2020-1", "2020-01'; DROP TABLE encounters; --", "Jan 2020"])
def test_a_month_must_look_like_2020_01(month):
    with pytest.raises(ValueError):
        z_score_sql("visit_type", month)
