"""Vega-Lite charts for the brief. Code builds them from the data: the model never writes a number in one.

The Lead marks where charts go with a line like [chart: insurer | Humana]. add_charts() swaps each
marker for two charts, as ```vega-lite code blocks that the page draws:
- trend_chart: the group's visits per month, its usual range (mean +- 2 SD), and the month under review marked.
- breakdown_chart: the segments that explain the change: their share of the change vs their usual share.
"""

import json
import re
from functools import cache

from detect import BASELINE_MONTHS, RED_Z, THRESHOLD, break_down, detect, explaining_segments, month_name, monthly_visits
from tools.db import db

SCHEMA = "https://vega.github.io/schema/vega-lite/v5.json"
MARKER = re.compile(r"\[chart: *(\w+) *\| *(.+?) *\]")

# The page's colours (index.html's :root): shades of its deep teal for everything; amber and red
# only for how unusual a change is. The page's Vega config sets the fonts.
TEAL, SOFT_TEAL, PALE_TEAL, INK = "#0b5d5e", "#4f9a94", "#a8cfca", "#1d2826"
AMBER, RED = "#a15c07", "#b42318"

DIMENSION_NAMES = {"visit_type": "Visit type", "insurer": "Insurer", "diagnosis": "Diagnosis", "age_band": "Age band"}
VISIT_TYPES = {"urgentcare": "Urgent care"}  # the others just get a capital letter


def label(dimension: str, value: str) -> str:
    """A group or segment's name for people: 'NO_INSURANCE' -> 'No insurance', 'inpatient' -> 'Inpatient',
    'Anemia (disorder)' -> 'Anemia', '(none recorded)' -> 'No diagnosis recorded'. The data keeps the raw names."""
    if value == "(none recorded)":
        return {"diagnosis": "No diagnosis recorded", "insurer": "No insurer recorded"}.get(dimension, "None recorded")
    if dimension == "insurer" and value == "NO_INSURANCE":
        return "No insurance"
    if dimension == "visit_type":
        return VISIT_TYPES.get(value, value.capitalize())
    if dimension == "diagnosis":
        return re.sub(r" \((disorder|finding)\)$", "", value)
    return value


def trend_chart(cursor, row: dict, month: str) -> dict:
    """row is one detect(month) row: its dimension, group, z, and the mean and SD of the 12 months before."""
    # No time zone on the dates: the browser reads them as local midnight on the 1st. With "2020-01-01"
    # alone it reads midnight UTC, which is Dec 31 in New York, and Jan 2020 lands on the Dec side.
    months = [{"month": f"{month}T00:00:00", "visits": visits}
              for month, visits in monthly_visits(cursor, row["dimension"], row["group"], month)]
    usual_range = {
        "start": months[-BASELINE_MONTHS - 1]["month"],  # the first of the 12 months before
        "end": months[-1]["month"],
        "low": row["mean"] - THRESHOLD * row["sd"],
        "high": row["mean"] + THRESHOLD * row["sd"],
    }
    latest = {**months[-1], "label": f"{month_name(month)}: z = {row['z']}"}
    # A label every 3 months, e.g. "Jan 2020"; every layer shares it, so the axis is drawn once
    axis = {"format": "%b %Y", "tickCount": {"interval": "month", "step": 3}, "labelAngle": -40, "labelOverlap": "greedy"}
    x = {"field": "month", "type": "temporal", "title": None, "axis": axis}
    y = {"field": "visits", "type": "quantitative", "title": "Visits", "scale": {"zero": False}}
    return {
        "$schema": SCHEMA,
        "title": {"text": f"{label(row['dimension'], row['group'])}: visits per month",
                  "subtitle": f"Shaded: the usual range, mean ± {THRESHOLD:g} SD of the 12 months before {month_name(month)}"},
        "width": "container",
        "height": 180,
        "layer": [
            {"data": {"values": [usual_range]}, "mark": {"type": "rect", "opacity": 0.14, "color": SOFT_TEAL},
             "encoding": {"x": {"field": "start", "type": "temporal", "title": None, "axis": axis}, "x2": {"field": "end"},
                          "y": {"field": "low", "type": "quantitative"}, "y2": {"field": "high"}}},
            {"data": {"values": months}, "mark": {"type": "line", "point": True, "color": TEAL},
             "encoding": {"x": x, "y": y}},
            {"data": {"values": [latest]},
             "mark": {"type": "point", "filled": True, "size": 130, "color": RED if abs(row["z"]) > RED_Z else AMBER},
             "encoding": {"x": x, "y": y}},
            {"data": {"values": [latest]}, "mark": {"type": "text", "align": "right", "dx": -10, "dy": -10, "color": INK},
             "encoding": {"x": x, "y": y, "text": {"field": "label"}}},
        ],
    }


def breakdown_chart(breakdown: dict) -> dict | None:
    """For each dimension with a segment that explains the change: every segment's share of it."""
    dimensions = sorted({dimension for dimension, _ in explaining_segments(breakdown)})
    if not dimensions:
        return None
    rows = [
        {"dimension": DIMENSION_NAMES[dimension], "segment": label(dimension, s["segment"]),
         "share_of_change": s["share_of_change_pct"], "usual_share": s["usual_share_pct"]}
        for dimension in dimensions
        for s in breakdown["breakdowns"][dimension]
    ]
    # labelLimit: a long name is cut short with "…", so the bars keep most of the width
    y = {"field": "segment", "type": "nominal", "title": None, "axis": {"labelLimit": 150},
         "sort": {"field": "share_of_change", "order": "descending"}}
    # Few ticks, and any label that would overlap another is dropped: the chart is often half the page wide
    x_axis = {"tickCount": 4, "labelOverlap": "greedy", "labelFlush": True}
    x = {"type": "quantitative", "title": "% of the change", "axis": x_axis}
    # Both layers give the same x axis, so Vega-Lite merges them into one. (If one layer
    # says "axis": None, the merged axis is dropped and the chart has no x axis at all.)
    return {
        "$schema": SCHEMA,
        "title": {"text": f"{label(breakdown['dimension'], breakdown['group'])}: where the change came from",
                  "subtitle": "Bar: the segment's share of the change. Tick: its usual share of the visits."},
        "width": "container",
        "data": {"values": rows},
        "layer": [
            {"mark": "bar",
             "encoding": {"y": y, "x": {**x, "field": "share_of_change"},
                          "color": {"field": "dimension", "type": "nominal", "title": None,
                                    "scale": {"range": [TEAL, SOFT_TEAL, PALE_TEAL]}}}},
            {"mark": {"type": "tick", "color": INK, "thickness": 2},
             "encoding": {"y": y, "x": {**x, "field": "usual_share"}}},
        ],
    }


# cache: one group's charts for one month never change (the database is read-only). Don't change the list.
@cache
def group_charts(dimension: str, group: str, month: str) -> list[dict]:
    """A group flagged in month ('2020-01'): its trend, and (if a segment explains it) its breakdown.
    [] if it isn't flagged that month."""
    with db.cursor() as cursor:  # its own cursor: DuckDB connections aren't thread-safe
        row = next((r for r in detect(cursor, month) if r["flagged"] and (r["dimension"], r["group"]) == (dimension, group)), None)
        if not row:
            return []
        specs = [trend_chart(cursor, row, month), breakdown_chart(break_down(cursor, dimension, group, month))]
    return [spec for spec in specs if spec]


def add_charts(markdown: str, month: str) -> str:
    """Swap each [chart: dimension | group] marker for that group's charts in month (none if it isn't flagged)."""
    # Blank lines around each block, so Markdown sees them even right after a bullet
    return MARKER.sub(
        lambda marker: "".join(f"\n\n```vega-lite\n{json.dumps(spec)}\n```\n\n" for spec in group_charts(marker[1], marker[2], month)),
        markdown,
    )
