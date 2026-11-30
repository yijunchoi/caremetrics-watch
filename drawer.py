"""The rows tables in the page's "How this was found" drawer, made on the server.

A tool's result goes to the page as a table, with two changes:
- A row with a group of 1 to 10 patients or visits is left out, by the rule no_small_groups uses
  (guardrails.is_small). Results from run_sql and break_down have passed that guardrail already,
  but find_changes has none, and the page should never get a small group from any tool.
- Names are display names: 'NO_INSURANCE' -> 'No insurance', 'inpatient' -> 'Inpatient' (charts.label).
"""

import json

from charts import DIMENSION_NAMES, label
from guardrails import drop_small_groups

# Result columns that hold one dimension's values: break_down and find_changes name them after
# the dimension; the Analyst's SQL often after the database column.
VALUE_COLUMNS = {
    "visit_type": "visit_type", "encounterclass": "visit_type",
    "insurer": "insurer", "payer": "insurer",
    "diagnosis": "diagnosis", "reasondescription": "diagnosis",
    "age_band": "age_band",
}


def rows_table(result: str) -> dict | None:
    """A tool result as {"columns", "rows", "hidden"} (hidden: how many rows were left out), or None if it has no rows.

    Takes run_sql and break_down's {"columns": [...], "rows": [...]}, and find_changes' list of objects.
    """
    try:
        data = json.loads(result)
    except (TypeError, json.JSONDecodeError):
        return None
    if isinstance(data, list) and data and isinstance(data[0], dict):
        columns = list(data[0])
        rows = [[item.get(column) for column in columns] for item in data]
    elif isinstance(data, dict) and isinstance(data.get("columns"), list) and isinstance(data.get("rows"), list):
        columns, rows = data["columns"], data["rows"]
    else:
        return None
    rows, hidden = drop_small_groups(columns, rows)
    return {"columns": columns, "rows": [display_names(columns, row) for row in rows], "hidden": hidden}


def display_names(columns: list[str], row: list) -> list:
    """The row with each name it knows swapped for its display name."""
    raw = dict(zip(columns, row))  # break_down's rows say which dimension each segment is in
    shown = []
    for column, value in zip(columns, row):
        if not isinstance(value, str):
            shown.append(value)
        elif column == "dimension":
            shown.append(DIMENSION_NAMES.get(value, value))
        elif column in ("segment", "group") and raw.get("dimension") in DIMENSION_NAMES:
            shown.append(label(raw["dimension"], value))
        elif column.lower() in VALUE_COLUMNS:
            shown.append(label(VALUE_COLUMNS[column.lower()], value))
        else:
            shown.append(value)
    return shown
