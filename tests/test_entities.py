"""Named entity matching (tools/entities.py): everyday words and typos -> the exact values in the data.

    uv run pytest tests/test_entities.py
"""

import pytest

from tools.entities import expand, find


@pytest.mark.parametrize("question, filter_", [
    ("How many ER visits were there?", "encounters.ENCOUNTERCLASS = 'emergency'"),
    ("Show me urgent care visits", "encounters.ENCOUNTERCLASS = 'urgentcare'"),
    ("Visits by Blue Cross patients", "payers.NAME = 'Blue Cross Blue Shield'"),
    ("How many uninsured patients?", "payers.NAME = 'NO_INSURANCE'"),
    ("Heart failure admissions", "encounters.REASONDESCRIPTION = 'Chronic congestive heart failure (disorder)'"),
    ("Visits by kids", "encounters.AGE_BAND = '0-17'"),
    ("Visits by seniors", "encounters.AGE_BAND IN ('65-79', '80+')"),
    ("Humana patients aged 18 to 34", "encounters.AGE_BAND = '18-34'"),  # "18 to 34" is the band 18-34
])
def test_everyday_names_match_the_data(question, filter_):
    assert any(filter_ in line for line in find(question))


@pytest.mark.parametrize("question, filter_", [
    ("ER visits for medicar patients", "payers.NAME = 'Medicare'"),
    ("medicaide pregnancys", "payers.NAME = 'Medicaid'"),
    ("acute bronchitus in children", "encounters.REASONDESCRIPTION = 'Acute bronchitis (disorder)'"),
])
def test_a_typo_still_matches(question, filter_):
    assert any(filter_ in line for line in find(question))


def test_the_longest_phrase_wins():
    # "acute bronchitis" is one diagnosis, not "acute" plus "bronchitis"
    lines = [line for line in find("acute bronchitis visits") if "REASONDESCRIPTION" in line]
    assert lines == ['"acute bronchitis" is diagnosis: encounters.REASONDESCRIPTION = \'Acute bronchitis (disorder)\'']


def test_numbers_must_match_exactly():
    # "over 60" is close to "over 65", but it isn't the same age band
    assert not any("AGE_BAND" in line for line in find("patients over 60"))


def test_a_question_with_no_names_matches_nothing():
    assert find("What changed this month?") == []


def test_expand_appends_the_matches_and_leaves_other_questions_alone():
    assert expand("ER visits").startswith("ER visits\n\nMatched in the data:\n- ")
    assert expand("What changed this month?") == "What changed this month?"
