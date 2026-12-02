"""The Lead: answers "What changed this month?" with detect.py and one Breakdown Analyst per flagged group."""

import json
from functools import cache

from agents import Agent, RunContextWrapper, function_tool
from agents.tool_context import ToolContext

from background import BackgroundAgents
from charts import label
from detect import (DIMENSIONS, RED_Z, THRESHOLD, break_down, detect, explaining_segments, month_name, month_words,
                    monthly_visits, same_changes, z_score_sql)
from guardrails import no_identifiers_in_answer
from team.breakdown import start_breakdown
from team.models import SETTINGS, STRONG_MODEL
from tools.db import SQL_RUN, db


# cache: one answer per month. The database is read-only, so a month's answer can't change while the
# app runs, and the first call for a month takes ~4 s. Don't change the list it returns.
@cache
def flagged_changes(month: str) -> list[dict]:
    """The groups flagged in month ('2020-01'), biggest change first. find_changes gives them to the
    Lead; /changes to the page.

    visits is the line the brief and the cards show: "usual 2,364/month → 1,985 in Jan 2020 (-16.0%)".
    same_change_as names the other flagged groups that are the same change (detect.same_changes).
    For the page only: label, its name for people (charts.label); linked, the same_change_as groups'
    labels; explained_by, the segments that explain the change (detect.explaining_segments, so the
    same rule as the analysts), each with its share of the change, so the page can find the top
    cause; and sd and months, for the sparkline and its usual range.
    """
    with db.cursor() as cursor:  # its own cursor: DuckDB connections aren't thread-safe
        flagged = [row for row in detect(cursor, month) if row["flagged"]]
        # Each group's breakdown once: same_changes and explained_by both use it
        breakdowns = {(r["dimension"], r["group"]): break_down(cursor, r["dimension"], r["group"], month) for r in flagged}
        months = {key: [visits for _, visits in monthly_visits(cursor, *key, month)] for key in breakdowns}
    pairs = same_changes(breakdowns)

    def same_as(me):  # the other flagged groups that are this same change, as (dimension, group)
        return [other for pair in pairs if me in pair for other in pair - {me}]

    def share(key, dimension, segment):  # the segment's share_of_change_pct, from its breakdown row
        return next(row["share_of_change_pct"] for row in breakdowns[key]["breakdowns"][dimension] if row["segment"] == segment)

    def explained_by(key):  # e.g. [{"dimension": "age_band", "segment": "80+", "label": "80+", "share_of_change_pct": 128}]
        return [{"dimension": d, "segment": s, "label": label(d, s), "share_of_change_pct": share(key, d, s)}
                for d, s in sorted(explaining_segments(breakdowns[key]))]

    changes = []
    for r in flagged:
        key = (r["dimension"], r["group"])
        changes.append({
            "dimension": r["dimension"], "group": r["group"], "visits_this_month": r["latest"],
            "usual_monthly_visits": r["mean"], "change_pct": r["change_pct"], "z": r["z"],
            "visits": f"usual {r['mean']:,.0f}/month → {r['latest']:,} in {month_name(month)} ({r['change_pct']:+.1f}%)",
            "level": "red" if abs(r["z"]) > RED_Z else "amber",
            "same_change_as": [group for _, group in same_as(key)],
            "label": label(*key),
            "linked": [label(*other) for other in same_as(key)],
            "explained_by": explained_by(key),
            "sd": r["sd"],
            "months": months[key],
        })
    return changes


PAGE_ONLY = {"label", "linked", "explained_by", "sd", "months"}  # the Lead gets the analysts' findings for these instead


@function_tool
def find_changes(ctx: ToolContext[BackgroundAgents]) -> str:
    """List the groups whose visits this month are far from their usual month, biggest change first."""
    month = ctx.context.month  # the run's month, not the model's choice
    # The SQL that found them, for the page. flagged_changes is cached, so it ran once, at the first call.
    SQL_RUN[ctx.tool_call_id] = [z_score_sql(dimension, month) for dimension in DIMENSIONS]
    changes = [{k: v for k, v in c.items() if k not in PAGE_ONLY} for c in flagged_changes(month)]
    return json.dumps(changes, ensure_ascii=False)  # ensure_ascii off: keep the → as it is


# {month} is filled in for each run (instructions() below); {threshold} is detect.THRESHOLD.
INSTRUCTIONS = """\
You write the monthly review of one hospital's visits: what changed in {month}, and why.

1. Call find_changes once. It lists every group (a visit type, insurer, diagnosis or age band)
   whose {month} visits are more than {threshold} standard deviations from the 12 months before.
2. Call start_breakdown once for every group it lists, all at once. Each starts a Breakdown
   Analyst in the background.
3. Reply with one line: how many changes you are checking. Don't wait for the analysts. When the
   last one finishes, you get all their <task-notification> messages at once.

When the <task-notification> messages arrive, write the brief, in Markdown:
- A first line: how many groups changed in {month}.
- "## Explained": one bullet per group whose finding lists segments in explained_by, in the order
  find_changes gave: the group in bold, a colon, its visits line copied as it is, a full stop,
  then the finding's summary, copied word for word, e.g.
  "**Humana**: usual 1,121/month → 892 in {month} (-20.4%). Humana visits fell by 229 to 892. Visits by patients 18-34 fell by 235 (more than the whole drop), though they're usually only 34% of Humana visits." If you add a number about a segment, a segment "accounts for" its
  change, never its {month} count: 0-17 bronchitis visits rose from 20 to 96, so they account for
  76 of the increase, not 96.
  If find_changes lists groups in its same_change_as, end the bullet with "Same change as" those
  groups. Never call groups the same change otherwise, even when one explains the other:
  80+ explains the emergency rise, but most of the 80+ rise is something else.
  Under each of these bullets, put a line with only [chart: <dimension> | <group>], with both
  names exactly as find_changes gives them, e.g. [chart: insurer | Humana]. The page puts the
  group's charts there.
- "## Spread across the group": the groups with no explaining segment, one bullet each with only
  the group and its visits line, e.g. "**80+**: usual 928/month → 1,306 in {month} (+40.7%)".
- If an analyst failed or was stopped, list its group under "## Not checked".
Use only numbers from find_changes and the findings. Never name or describe individual patients."""


def instructions(ctx: RunContextWrapper[BackgroundAgents], agent: Agent) -> str:
    """The instructions for the run's month. The SDK calls this at the start of every run."""
    return INSTRUCTIONS.format(threshold=f"{THRESHOLD:g}", **month_words(ctx.context.month))


lead = Agent(
    name="Lead",
    handoff_description="Writes the monthly review: what changed this month, and why.",
    instructions=instructions,
    # flash, not flash-lite: with 20 findings at once, flash-lite filed spread-out changes under "Explained".
    model=STRONG_MODEL,
    model_settings=SETTINGS,
    tools=[find_changes, start_breakdown],
    output_guardrails=[no_identifiers_in_answer],
)
