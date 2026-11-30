"""The guardrails and the drawer's small-group rule, on cases written by hand. No model.

The cases are the ones in evals/check_guardrails.py, so the script and the tests check the same thing.

    uv run pytest tests/test_guardrails.py
"""

import json

import pytest

from drawer import rows_table
from evals.check_guardrails import (
    ANSWER_CASES,
    BREAKDOWN_WITH_SMALL_SEGMENT,
    CHANGES_WITH_SMALL_GROUP,
    QUERY_CASES,
    RESULT_CASES,
    on_answer,
    on_query,
    on_result,
    small_group_message,
)
from guardrails import is_small


@pytest.mark.parametrize("guard, query, expected", QUERY_CASES, ids=lambda case: str(case)[:50])
def test_query_guardrails(guard, query, expected):
    assert on_query(guard, query) == expected


@pytest.mark.parametrize("guard, result, expected", RESULT_CASES, ids=lambda case: str(case)[:50])
def test_result_guardrails(guard, result, expected):
    assert on_result(guard, result) == expected


@pytest.mark.parametrize("text, expected", ANSWER_CASES)
def test_answer_guardrail(text, expected):
    assert on_answer(text) == expected


def test_small_group_rejection_never_says_the_small_number():
    # The model reads the rejection, and would pass the number on
    assert "2" not in small_group_message().replace("11", "")


@pytest.mark.parametrize("column, value, small", [
    ("patients", 7, True),
    ("visits_latest", 10, True),
    ("patients", 11, False),       # 11 is the smallest group we show
    ("visits", 0, False),          # none is not a small group
    ("usual_visits", 8.3, False),  # a monthly average, not a group of people
    ("year", 3, False),            # not a count of people or visits
])
def test_is_small(column, value, small):
    assert is_small(column, value) == small


def test_drawer_hides_a_small_segment_and_keeps_the_rest():
    table = rows_table(json.dumps(BREAKDOWN_WITH_SMALL_SEGMENT))
    assert table["hidden"] == 1
    assert "Humana" not in json.dumps(table)
    assert table["rows"] == [["Insurer", "No insurance", 875, 1200.4, 610, 1900]]  # with display names


def test_drawer_hides_a_small_group_from_a_tool_with_no_guardrail():
    table = rows_table(json.dumps(CHANGES_WITH_SMALL_GROUP))
    assert table["hidden"] == 1
    assert table["rows"] == [["Urgent care", "Visit type", 412]]


def test_drawer_has_no_table_for_a_result_without_rows():
    assert rows_table("Async agent launched successfully.") is None
