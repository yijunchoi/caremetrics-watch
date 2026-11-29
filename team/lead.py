"""The Lead: answers "What changed this month?" with detect.py and one Breakdown Analyst per flagged group."""

import json

from agents import Agent, function_tool

from detect import THRESHOLD, detect, same_changes
from guardrails import no_identifiers_in_answer
from team.breakdown import start_breakdown
from team.models import SETTINGS, STRONG_MODEL
from tools.db import db


@function_tool
def find_changes() -> str:
    """List the groups whose Jan 2020 visits are far from their usual month, biggest change first.

    same_change_as names the other flagged groups that are the same change (detect.same_changes).
    """
    with db.cursor() as cursor:  # its own cursor: DuckDB connections aren't thread-safe
        flagged = [row for row in detect(cursor) if row["flagged"]]
        pairs = same_changes(cursor, [(r["dimension"], r["group"]) for r in flagged])

    def same_as(r):  # the other flagged groups that are this same change
        me = (r["dimension"], r["group"])
        return [group for pair in pairs if me in pair for _, group in pair - {me}]

    return json.dumps([
        {"dimension": r["dimension"], "group": r["group"], "visits_jan_2020": r["latest"],
         "usual_monthly_visits": r["mean"], "change_pct": r["change_pct"], "z": r["z"],
         "same_change_as": same_as(r)}
        for r in flagged
    ])


INSTRUCTIONS = f"""\
You write the monthly review of one hospital's visits: what changed in Jan 2020, and why.

1. Call find_changes once. It lists every group (a visit type, insurer, diagnosis or age band)
   whose Jan 2020 visits are more than {THRESHOLD:g} standard deviations from the 12 months before.
2. Call start_breakdown once for every group it lists, all at once. Each starts a Breakdown
   Analyst in the background.
3. Reply with one line: how many changes you are checking. Don't wait for the analysts. When the
   last one finishes, you get all their <task-notification> messages at once.

When the <task-notification> messages arrive, write the brief, in Markdown:
- A first line: how many groups changed in Jan 2020.
- "## Explained": one bullet per group whose finding lists segments in explained_by, in the order
  find_changes gave: the group, its visits (usual -> Jan 2020, change %), then the finding's
  summary, copied word for word. If you add a number about a segment, a segment "accounts for" its
  change, never its Jan 2020 count: 0-17 bronchitis visits rose from 20 to 96, so they account for
  76 of the increase, not 96.
  If find_changes lists groups in its same_change_as, end the bullet with "Same change as" those
  groups. Never call groups the same change otherwise, even when one explains the other:
  80+ explains the emergency rise, but most of the 80+ rise is something else.
  Under each of these bullets, put a line with only [chart: <dimension> | <group>], with both
  names exactly as find_changes gives them, e.g. [chart: insurer | Humana]. The page puts the
  group's charts there.
- "## Spread across the group": the groups with no explaining segment, one bullet each with only
  the group and its visits, e.g. "**80+**: 928.1 -> 1306 (+40.7%)".
- If an analyst failed or was stopped, list its group under "## Not checked".
Use only numbers from find_changes and the findings. Never name or describe individual patients."""

lead = Agent(
    name="Lead",
    handoff_description="Writes the monthly review: what changed this month, and why.",
    instructions=INSTRUCTIONS,
    # flash, not flash-lite: with 20 findings at once, flash-lite filed spread-out changes under "Explained".
    model=STRONG_MODEL,
    model_settings=SETTINGS,
    tools=[find_changes, start_breakdown],
    output_guardrails=[no_identifiers_in_answer],
)
