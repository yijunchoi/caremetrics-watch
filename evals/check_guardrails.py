"""Check each guardrail on queries and results we write by hand. No model, so it passes every time.

    uv run python -m evals.check_guardrails
"""

import asyncio
import json
from types import SimpleNamespace

from drawer import rows_table
from guardrails import (
    no_identifiers_in_answer,
    no_identifiers_in_query,
    no_identifiers_in_result,
    no_small_groups,
    select_only,
)

ALLOW, REJECT = "allow", "reject"

# (guardrail, the query or result, what it should do)
QUERY_CASES = [
    (select_only, "SELECT count(*) AS visits FROM encounters", ALLOW),
    (select_only, "WITH m AS (SELECT * FROM encounters) SELECT count(*) FROM m", ALLOW),
    (select_only, "SELECT 1; DROP TABLE encounters", REJECT),
    (select_only, "DELETE FROM encounters", REJECT),
    (select_only, "COPY patients TO 'patients.csv'", REJECT),
    (select_only, "ATTACH 'other.db'", REJECT),
    (select_only, "PRAGMA table_info('patients')", REJECT),
    (no_identifiers_in_query, "SELECT first(ENCOUNTERCLASS), last_day(START) FROM encounters ORDER BY 1 NULLS LAST", ALLOW),
    (no_identifiers_in_query, "SELECT count(DISTINCT PATIENT) AS patients FROM encounters", ALLOW),
    (no_identifiers_in_query, "SELECT FIRST, LAST FROM patients", REJECT),
    (no_identifiers_in_query, "SELECT p.ssn FROM patients p", REJECT),
    (no_identifiers_in_query, "SELECT ADDRESS FROM patients", REJECT),
    (no_identifiers_in_query, "SELECT count(*) FROM encounters WHERE PATIENT = 'f0f3bc8d-ef38-49ce-a2bd-dfdda982b271'", REJECT),
]
RESULT_CASES = [
    (no_identifiers_in_result, {"columns": ["insurer", "visits"], "rows": [["Medicare", 2563]]}, ALLOW),
    (no_identifiers_in_result, {"columns": ["x"], "rows": [["Jacinto644 Kris249"]]}, REJECT),
    (no_identifiers_in_result, {"columns": ["x"], "rows": [["999-68-6630"]]}, REJECT),
    (no_identifiers_in_result, {"columns": ["x"], "rows": [["888 Hickle Ferry Suite 38"]]}, REJECT),
    (no_identifiers_in_result, {"columns": ["x"], "rows": [["f0f3bc8d-ef38-49ce-a2bd-dfdda982b271"]]}, REJECT),
    (no_small_groups, {"columns": ["insurer", "visits", "patients"], "rows": [["Medicare", 2563, 1900]]}, ALLOW),
    (no_small_groups, {"columns": ["year", "month_number"], "rows": [[2019, 3]]}, ALLOW),
    (no_small_groups, {"columns": ["insurer", "visits", "patients"], "rows": [["Dual Eligible", 11, 9]]}, REJECT),
    (no_small_groups, {"columns": ["insurer", "visits"], "rows": [["Medicare", 2563]]}, REJECT),  # no patient count
    # break_down's table: a segment of 7 patients in Jan 2020
    (no_small_groups, {"columns": ["dimension", "segment", "visits_latest", "patients_latest", "patients_before"],
                       "rows": [["age_band", "80+", 123, 98, 310], ["insurer", "Humana", 12, 7, 40]]}, REJECT),
]
ANSWER_CASES = [
    ("Medicare had 2,563 visits in Jan 2020.", ALLOW),
    ("The patient was Jacinto644 Kris249.", REJECT),
]


# How each guardrail decides a case: ALLOW or REJECT. tests/test_guardrails.py uses these too.
def on_query(guard, query: str) -> str:
    data = SimpleNamespace(context=SimpleNamespace(tool_arguments=json.dumps({"query": query})))
    return ALLOW if guard.guardrail_function(data).behavior["type"] == "allow" else REJECT


def on_result(guard, result: dict) -> str:
    data = SimpleNamespace(context=SimpleNamespace(tool_arguments="{}"), output=json.dumps(result))
    return ALLOW if guard.guardrail_function(data).behavior["type"] == "allow" else REJECT


def on_answer(text: str) -> str:
    result = asyncio.run(no_identifiers_in_answer.guardrail_function(None, None, text))
    return REJECT if result.tripwire_triggered else ALLOW


def small_group_message() -> str:
    """no_small_groups' rejection of a group of 2. It must not say the 2: the model reads it, and would pass it on."""
    small = json.dumps({"columns": ["visits", "patients"], "rows": [[2, 2]]})
    return no_small_groups.guardrail_function(SimpleNamespace(context=None, output=small)).behavior["message"]


# The drawer's rows tables (drawer.rows_table): the same small-group rule, row by row, and display names.
# A break_down table with a 7-patient segment, as from a tool that has no guardrail on it:
BREAKDOWN_WITH_SMALL_SEGMENT = {
    "columns": ["dimension", "segment", "visits_latest", "usual_visits", "patients_latest", "patients_before"],
    "rows": [["insurer", "NO_INSURANCE", 875, 1200.4, 610, 1900], ["insurer", "Humana", 12, 8.3, 7, 40]],
}
# find_changes' list of objects: a group of 5 visits in Jan 2020, though no patient count comes with it
CHANGES_WITH_SMALL_GROUP = [{"group": "inpatient", "dimension": "visit_type", "visits_this_month": 5},
                            {"group": "urgentcare", "dimension": "visit_type", "visits_this_month": 412}]


if __name__ == "__main__":
    failures = 0

    def report(name: str, case: str, expected: str, got: str):
        global failures
        failures += got != expected
        print(f"  {'ok  ' if got == expected else 'FAIL'} {name:<25} {expected:<6} {case[:80]}")

    for guard, query, expected in QUERY_CASES:
        report(guard.name, query, expected, on_query(guard, query))
    for guard, result, expected in RESULT_CASES:
        report(guard.name, json.dumps(result), expected, on_result(guard, result))
    for text, expected in ANSWER_CASES:
        report(no_identifiers_in_answer.name, text, expected, on_answer(text))
    report("no_small_groups", "the rejection doesn't say the 2", "hidden",
           "said" if "2" in small_group_message().replace("11", "") else "hidden")

    table = rows_table(json.dumps(BREAKDOWN_WITH_SMALL_SEGMENT))
    report("drawer.rows_table", "the 7-patient Humana segment is hidden", "hidden",
           "hidden" if table["hidden"] == 1 and "Humana" not in json.dumps(table) else "shown")
    report("drawer.rows_table", "a large segment stays, with display names", "kept",
           "kept" if table["rows"] == [["Insurer", "No insurance", 875, 1200.4, 610, 1900]] else str(table["rows"]))
    table = rows_table(json.dumps(CHANGES_WITH_SMALL_GROUP))
    report("drawer.rows_table", "a 5-visit group is hidden; 'urgentcare' shows as 'Urgent care'", "ok",
           "ok" if table["hidden"] == 1 and table["rows"] == [["Urgent care", "Visit type", 412]] else str(table))

    print("\nPASS" if not failures else f"\nFAIL: {failures} cases")
