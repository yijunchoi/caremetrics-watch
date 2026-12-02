import asyncio
import json
import logging
import time
import uuid
from pathlib import Path

import uvicorn
from agents import OutputGuardrailTripwireTriggered, Runner, RunHooks, SQLiteSession, set_tracing_disabled
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from background import BackgroundAgents
from charts import add_charts, group_charts
from detect import month_name, review_months
from drawer import rows_table
from guardrails import find_identifiers
from team import breakdown
from team.desk import desk
from team.lead import flagged_changes
from tools.db import SQL_RUN, db
from tools.entities import expand, find
from usage import FIELDS, add_up

load_dotenv()

# Traces upload to OpenAI by default, which needs an OpenAI key. We're on Gemini.
set_tracing_disabled(True)


class RecordToolCalls(RunHooks):
    """Records what the agents did, for the page. Make a new one per request.

    tool_calls: every tool call and handoff, in order (the evals check these).
    trace: one step per agent run, in order, for "How this was found": the agent, how long it
    took, its model calls and tokens, and its tool calls with the SQL they ran (tools.db.SQL_RUN)
    and how long each took.
    A step starts when the SDK starts the agent, and ends when it answers or hands off. The Lead
    has two steps: one to start the analysts, and one, after they finish, to write the brief.
    """

    def __init__(self):
        self.tool_calls = []
        self.trace = []
        self.started = {}  # when each running agent or tool call started, by agent name or tool_call_id

    def step(self, agent_name: str) -> dict:
        """The agent's latest step."""
        return next(step for step in reversed(self.trace) if step["agent"] == agent_name)

    def end_step(self, agent) -> None:
        if agent.name in self.started:
            self.step(agent.name)["seconds"] = round(time.monotonic() - self.started.pop(agent.name), 1)

    async def on_agent_start(self, context, agent):
        self.trace.append({"agent": agent.name, "seconds": None, "usage": dict.fromkeys(FIELDS, 0), "tool_calls": []})
        self.started[agent.name] = time.monotonic()

    async def on_agent_end(self, context, agent, output):
        self.end_step(agent)

    async def on_llm_end(self, context, agent, response):
        # One model call ended: add its tokens to the agent's step
        usage = self.step(agent.name)["usage"]
        for field in FIELDS:
            usage[field] += getattr(response.usage, field)

    async def on_handoff(self, context, from_agent, to_agent):
        self.tool_calls += [{"name": "handoff", "args": {"to": to_agent.name}, "result": "", "agent": from_agent.name}]
        self.step(from_agent.name)["tool_calls"].append({"name": "handoff", "args": {"to": to_agent.name}, "result": "", "sql": [], "seconds": 0})
        self.end_step(from_agent)

    async def on_tool_start(self, context, agent, tool):
        self.started[context.tool_call_id] = time.monotonic()

    async def on_tool_end(self, context, agent, tool, result):
        # agent.name tells the page which agent made the call.
        call = {"name": tool.name, "args": json.loads(context.tool_arguments), "result": str(result), "agent": agent.name}
        self.tool_calls += [call]
        table = rows_table(call["result"])  # small groups left out, display names
        self.step(agent.name)["tool_calls"].append({
            **call,
            "result": "" if table else call["result"],  # a table replaces the raw rows: the page gets only the table
            "table": table,
            "sql": SQL_RUN.pop(context.tool_call_id, []),  # [] for a tool that runs no SQL
            "seconds": round(time.monotonic() - self.started.pop(context.tool_call_id, time.monotonic()), 2),
        })


SESSIONS_DB = "conversations.db"
# The months the page can review, oldest first ('2019-02' to '2020-01'), and the one it opens on
with db.cursor() as cursor:
    MONTHS = review_months(cursor)
LATEST = MONTHS[-1]



def chance_flags() -> dict | None:
    """How many flags a month appear by chance, for the line under the headline: the mean over the
    months with nothing planted, from evals/results/detector.json (evals/check_detector.py writes it).
    Read from the file, not worked out here: running detect() on 11 months adds ~5 s to every cold
    start. None if the file isn't there: the page then leaves the line out."""
    path = Path(__file__).parent / "evals" / "results" / "detector.json"
    if not path.exists():
        return None
    report = json.loads(path.read_text(encoding="utf-8"))
    flags = [m["flags"] for m in report["other_months"]]
    return {"groups": report["groups"], "threshold": report["threshold"],
            "months": len(flags), "mean_flags": round(sum(flags) / len(flags), 1)}


CHANCE = chance_flags()  # read once, at startup
# The background agents of each chat request still running, by session id, for /progress
RUNNING: dict[str, BackgroundAgents] = {}

app = FastAPI()


class ChatRequest(BaseModel):
    message: str
    session_id: str | None = None
    month: str | None = None  # the month under review, e.g. '2020-01'; None: the latest


def checked(month: str | None) -> str:
    """The month to review: the one asked for, if it can be reviewed, or the latest if none."""
    if month is None:
        return LATEST
    if month not in MONTHS:
        raise HTTPException(404, f"{month!r} can't be reviewed: pick one of {MONTHS[0]} to {MONTHS[-1]}")
    return month


# What the page shows when a model call fails. The details go to the server's log, not the page:
# they can hold internal names, and mean nothing to the analyst.
FAILED = "The analysis didn't finish (the model service was busy or timed out). Try again."


class ChatResponse(BaseModel):
    response: str
    session_id: str
    failed: bool = False  # the agents didn't finish: the page offers Try again
    tool_calls: list[dict]
    trace: list[dict] = []  # for "How this was found": RecordToolCalls.trace
    usage: dict | None = None  # the whole answer's model calls and tokens: usage.add_up


@app.get("/")
def index():
    # no-cache: browsers otherwise keep serving an old page after a redeploy
    return FileResponse(Path(__file__).parent / "index.html", headers={"Cache-Control": "no-cache"})


@app.get("/evals")
def evals_page():
    """The latest eval run: pass@1 and pass^k per category, and the failures."""
    return FileResponse(Path(__file__).parent / "evals.html", headers={"Cache-Control": "no-cache"})


# The results files the /evals page reads, and the script that writes each one
EVAL_RESULTS = {"latest": "evals.run_evals", "detector": "evals.check_detector", "breakdowns": "evals.check_breakdowns"}


@app.get("/evals/{name}.json")
def evals_results(name: str):
    """What an eval script wrote on its last full run. Only these three names: never any other file."""
    if name not in EVAL_RESULTS:
        raise HTTPException(404, f"No such eval results: {name}")
    path = Path(__file__).parent / "evals" / "results" / f"{name}.json"
    if not path.exists():
        raise HTTPException(404, f"Not run yet: run uv run python -m {EVAL_RESULTS[name]}")
    return FileResponse(path, headers={"Cache-Control": "no-cache"})


@app.post("/chat", response_model=ChatResponse)
async def chat(request: ChatRequest):
    # A new SQLiteSession on the same file sees the same history.
    session_id = request.session_id or str(uuid.uuid4())
    month = checked(request.month)
    session = SQLiteSession(session_id, SESSIONS_DB)
    hooks = RecordToolCalls()

    # Named entity matching runs before the agents, like retrieval in RAG. Record it like a tool call.
    matches = find(request.message)
    if matches:
        call = {"name": "match_entities", "args": {"question": request.message}, "result": "\n".join(matches), "agent": "app"}
        hooks.tool_calls += [call]
        hooks.trace += [{"agent": "Entity matching", "seconds": None, "tool_calls": [{**call, "sql": [], "seconds": None}]}]

    # The run's context: the month every agent works on, and the Lead starts Breakdown Analysts through it.
    background = BackgroundAgents(hooks, month)
    RUNNING[session_id] = background  # so /progress can say how many analysts are done
    failed = False  # set when a model call fails
    try:
        # Every message starts at the Desk; the session gives it the conversation so far.
        first = await Runner.run(desk, expand(request.message), session=session, context=background,
                                 hooks=hooks, max_turns=20)
        background.usages.append(first.context_wrapper.usage)
        # If the Lead started Breakdown Analysts, keep it going until they have all reported.
        result = await background.finish(first)
        # The session saved the first turn by itself. Save the later turns too, for follow-up questions.
        await session.add_items(result.to_input_list()[len(first.to_input_list()):])
        # The Lead marks where charts go; code builds them. The session keeps the short markers.
        response, tool_calls = add_charts(str(result.final_output), month), hooks.tool_calls
    except OutputGuardrailTripwireTriggered as e:
        if e.run_data:  # the run the guardrail stopped still cost tokens
            background.usages.append(e.run_data.context_wrapper.usage)
        # The answer had a patient identifier in it: show why, never the answer itself.
        found = ", ".join(e.guardrail_result.output.output_info["found"])
        response = f"I can't share that: the answer included patient-identifying details ({found})."
        tool_calls = hooks.tool_calls
    except Exception as e:
        # Auth, billing, a model that is not running: show it in the chat, not as a 500.
        if getattr(e, "run_data", None):  # an SDK error keeps the failed run's usage
            background.usages.append(e.run_data.context_wrapper.usage)
        logging.exception("Chat request failed")  # the full traceback, in the server log
        response, tool_calls, failed = FAILED, hooks.tool_calls, True
    finally:
        background.cancel()  # stop any analyst still working after an error: they cost tokens
        RUNNING.pop(session_id, None)

    return ChatResponse(response=response, session_id=session_id, tool_calls=tool_calls, trace=hooks.trace,
                        usage=add_up(background.usages), failed=failed)


@app.get("/progress")
def progress(session_id: str):
    """While a chat request runs: how many Breakdown Analysts it started, and how many are done."""
    background = RUNNING.get(session_id)
    return background.progress() if background else {"started": 0, "done": 0}


@app.get("/months")
def months():
    """The months the header's dropdown offers, newest first, the one it starts on, and how many
    flags a month appear by chance (CHANCE), for the line under the headline."""
    return {"months": [{"month": m, "name": month_name(m)} for m in reversed(MONTHS)], "latest": LATEST, "chance": CHANCE}


@app.get("/changes")
def changes(month: str | None = None):
    """The groups flagged in the month, for the cards. detect.py only: no model, so it's instant
    after the month's first call (flagged_changes keeps each month's answer)."""
    return flagged_changes(checked(month))


def flagged_charts(dimension: str, group: str, month: str) -> list[dict]:
    """A flagged group's charts. Any other group is a 404, before anything runs or is cached for it."""
    if not any((c["dimension"], c["group"]) == (dimension, group) for c in flagged_changes(month)):
        raise HTTPException(404, f"{dimension} / {group} isn't a flagged group in {month}")
    return group_charts(dimension, group, month)


@app.get("/charts")
def charts(dimension: str, group: str, month: str | None = None):
    """One flagged group's two charts, so the page can draw them before its analyst finishes."""
    return flagged_charts(dimension, group, checked(month))


# One Breakdown Analyst run per group and month, shared by every click on its card
BRIEFS: dict[tuple[str, str, str], asyncio.Task] = {}


async def run_brief(dimension: str, group: str, month: str):
    """One Breakdown Analyst on one group. Returns its finding, its trace for "How this was found",
    and its model calls and tokens."""
    hooks = RecordToolCalls()
    # The same context as a chat run, for the month: the analyst starts no agents of its own
    result = await Runner.run(breakdown.breakdown_analyst, breakdown.task(dimension, group, month),
                              context=BackgroundAgents(hooks, month), hooks=hooks, max_turns=10)
    return result.final_output, hooks.trace, add_up([result.context_wrapper.usage])


@app.get("/brief")
async def brief(dimension: str, group: str, month: str | None = None):
    """One card's brief: a Breakdown Analyst's finding on that group, and the group's charts."""
    month = checked(month)
    charts = flagged_charts(dimension, group, month)  # a 404 for any other group: no agent starts on whatever the URL says
    key = (dimension, group, month)
    if key not in BRIEFS:
        BRIEFS[key] = asyncio.create_task(run_brief(dimension, group, month))
    try:
        finding, trace, usage = await BRIEFS[key]
    except Exception as e:
        BRIEFS.pop(key, None)  # don't keep a failure: the next click tries again
        logging.exception("Brief failed: %s / %s in %s", dimension, group, month)  # the full traceback, in the server log
        return {"error": FAILED, "retry": True, "charts": charts}  # retry: the page offers Try again
    if find_identifiers(finding.summary):  # the same check as on every chat answer
        return {"error": "The analysis included patient-identifying details, so it isn't shown.", "charts": charts}
    return {"finding": finding.model_dump(), "charts": charts, "trace": trace, "usage": usage}


@app.post("/clear")
async def clear(session_id: str | None = None):
    if session_id:
        await SQLiteSession(session_id, SESSIONS_DB).clear_session()
    return {"status": "ok"}


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8000)
