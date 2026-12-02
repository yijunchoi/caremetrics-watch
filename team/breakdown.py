"""The Breakdown Analyst: explains one flagged change. Runs in the background, one per flagged group."""

import json

from agents import Agent, RunContextWrapper, function_tool
from agents.tool_context import ToolContext
from pydantic import BaseModel

from background import BackgroundAgents
from charts import label
from detect import break_down, month_name, month_words
from guardrails import no_small_groups
from team.models import SETTINGS, STRONG_MODEL
from tools.db import SQL_RUN, RecordingCursor, db


@function_tool(name_override="break_down", tool_output_guardrails=[no_small_groups])
def break_down_tool(ctx: ToolContext[BackgroundAgents], dimension: str, group: str) -> str:
    """Split one group's change this month by each other dimension. Segments under 11 patients are left out.

    Args:
        dimension: The flagged group's dimension: 'visit_type', 'insurer', 'diagnosis' or 'age_band'.
        group: The flagged group, exactly as detect.py names it, e.g. 'emergency'.
    """
    # Each call gets its own cursor: DuckDB connections aren't thread-safe.
    with db.cursor() as cursor:
        cursor = RecordingCursor(cursor)  # keeps the SQL break_down runs, for the page
        try:
            result = break_down(cursor, dimension, group, ctx.context.month)  # the run's month, not the model's choice
        except (KeyError, ZeroDivisionError) as e:
            return json.dumps({"error": f"Can't break down {dimension} / {group}: {e!r}"})
        finally:
            SQL_RUN[ctx.tool_call_id] = cursor.queries
    # One table, in the columns-and-rows shape run_sql returns, so no_small_groups can check it.
    segments = [{"dimension": other, **s} for other, ss in result.pop("breakdowns").items() for s in ss]
    columns = list(segments[0]) if segments else []
    # Each name in plain words, for the summary: 'NO_INSURANCE' -> 'No insurance' (charts.label).
    # Beside the table, not in it: the page's table shows plain names already.
    plain_names = {result["group"]: label(dimension, result["group"])}
    plain_names |= {s["segment"]: label(s["dimension"], s["segment"]) for s in segments}
    return json.dumps({"group": result, "columns": columns, "rows": [list(s.values()) for s in segments],
                       "plain_names": plain_names})


class Segment(BaseModel):
    dimension: str  # 'visit_type', 'insurer', 'diagnosis' or 'age_band'
    segment: str  # exactly as break_down names it


class Finding(BaseModel):
    dimension: str
    group: str
    explained_by: list[Segment]  # empty: no single segment explains the change
    summary: str  # one or two sentences, with the numbers


INSTRUCTIONS = """\
You explain one flagged change in a hospital's {month} visits. Your task names the group.

1. Call break_down once, with the group's dimension and name. It returns the group's totals and
   one row per segment. Segments under 11 patients are left out: never mention or guess them.
2. For each segment it lists, share_of_change_pct is how much of the group's change came from that
   segment, and usual_share_pct is how much of the group's visits it usually has. If the change
   were spread evenly, the two would be about equal.
3. A segment explains the change when BOTH hold:
   - share_of_change_pct is 50 or more, and
   - points_above_usual is 30 or more.
   '(none recorded)' is never a cause.
4. List every segment that explains the change, from any dimension. A change can have a cause in
   two dimensions at once, e.g. age band 80+ and insurer Medicare. If no segment qualifies, list
   none: the change is spread across the group.
5. In summary, say in plain sentences where the change came from, with the numbers. First the
   group's change, then one sentence per segment that explains it, giving its change, its
   share_of_change_pct and its usual_share_pct, e.g. "Emergency visits rose by 96 to 377. Visits
   by patients 80+ rose by 123 (more than the whole rise), though they're usually only 12% of
   emergency visits." Say "of the rise" when the group rose and "of the drop" when it fell, e.g.
   "(86% of the drop)". When share_of_change_pct is over 100, the other segments moved the other
   way: say "more than the whole rise" or "more than the whole drop" instead of the percentage. Take every number
   from break_down, rounded as it gives it: never work one out yourself. A segment's part of the
   change is its change column, never its visits_latest: say "rose by 123", not "account for 157".
   If none qualifies, say the change is spread evenly.
6. In summary, call the group and each segment by its plain name from plain_names, never its raw
   name: "patients with no insurance", not "NO_INSURANCE"; "acute bronchitis", not "Acute
   bronchitis (disorder)". Write it in lower case mid-sentence, except an insurer's name
   (Medicare, Humana). In explained_by, give each segment exactly as break_down names it."""


def instructions(ctx: RunContextWrapper[BackgroundAgents], agent: Agent) -> str:
    """The instructions for the run's month. The SDK calls this at the start of every run."""
    return INSTRUCTIONS.format(**month_words(ctx.context.month))


breakdown_analyst = Agent(
    name="Breakdown Analyst",
    instructions=instructions,
    model=STRONG_MODEL,
    model_settings=SETTINGS,
    tools=[break_down_tool],
    output_type=Finding,
)


def task(dimension: str, group: str, month: str) -> str:
    """A Breakdown Analyst's task: one flagged group. Used here and by the page's /brief."""
    return f"Explain the {month_name(month)} change in {dimension} = {group!r}."


def start(background: BackgroundAgents, dimension: str, group: str) -> str:
    """Start one Breakdown Analyst in the background. Used by start_breakdown and the evals."""
    return background.start(breakdown_analyst, task(dimension, group, background.month), f"Break down {dimension} / {group}")


@function_tool
async def start_breakdown(ctx: RunContextWrapper[BackgroundAgents], dimension: str, group: str) -> str:
    """Start a Breakdown Analyst in the background on one flagged group. It returns at once.

    Args:
        dimension: The flagged group's dimension: 'visit_type', 'insurer', 'diagnosis' or 'age_band'.
        group: The flagged group, exactly as detect.py names it, e.g. 'emergency'.
    """
    return start(ctx.context, dimension, group)
