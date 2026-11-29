import asyncio
import json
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
from guardrails import find_identifiers
from team import breakdown
from team.desk import desk
from team.lead import flagged_changes
from tools.entities import expand, find

load_dotenv()

# Traces upload to OpenAI by default, which needs an OpenAI key. We're on Gemini.
set_tracing_disabled(True)


class RecordToolCalls(RunHooks):
    """Records each tool call and handoff for the page to show. Make a new one per request."""

    def __init__(self):
        self.tool_calls = []

    async def on_tool_end(self, context, agent, tool, result):
        # agent.name tells the page which agent made the call.
        self.tool_calls += [{
            "name": tool.name,
            "args": json.loads(context.tool_arguments),
            "result": str(result),
            "agent": agent.name,
        }]

    async def on_handoff(self, context, from_agent, to_agent):
        self.tool_calls += [{"name": "handoff", "args": {"to": to_agent.name}, "result": "", "agent": from_agent.name}]


SESSIONS_DB = "conversations.db"
# The background agents of each chat request still running, by session id, for /progress
RUNNING: dict[str, BackgroundAgents] = {}

app = FastAPI()


class ChatRequest(BaseModel):
    message: str
    session_id: str | None = None


class ChatResponse(BaseModel):
    response: str
    session_id: str
    tool_calls: list[dict]


@app.get("/")
def index():
    # no-cache: browsers otherwise keep serving an old page after a redeploy
    return FileResponse(Path(__file__).parent / "index.html", headers={"Cache-Control": "no-cache"})


@app.post("/chat", response_model=ChatResponse)
async def chat(request: ChatRequest):
    # A new SQLiteSession on the same file sees the same history.
    session_id = request.session_id or str(uuid.uuid4())
    session = SQLiteSession(session_id, SESSIONS_DB)
    hooks = RecordToolCalls()

    # Named entity matching runs before the agents, like retrieval in RAG. Record it like a tool call.
    matches = find(request.message)
    if matches:
        hooks.tool_calls += [{"name": "match_entities", "args": {"question": request.message},
                              "result": "\n".join(matches), "agent": "app"}]

    # The run's context: the Lead starts Breakdown Analysts through it.
    background = BackgroundAgents(hooks)
    RUNNING[session_id] = background  # so /progress can say how many analysts are done
    try:
        # Every message starts at the Desk; the session gives it the conversation so far.
        first = await Runner.run(desk, expand(request.message), session=session, context=background,
                                 hooks=hooks, max_turns=20)
        # If the Lead started Breakdown Analysts, keep it going until they have all reported.
        result = await background.finish(first)
        # The session saved the first turn by itself. Save the later turns too, for follow-up questions.
        await session.add_items(result.to_input_list()[len(first.to_input_list()):])
        # The Lead marks where charts go; code builds them. The session keeps the short markers.
        response, tool_calls = add_charts(str(result.final_output)), hooks.tool_calls
    except OutputGuardrailTripwireTriggered as e:
        # The answer had a patient identifier in it: show why, never the answer itself.
        found = ", ".join(e.guardrail_result.output.output_info["found"])
        response = f"I can't share that: the answer included patient-identifying details ({found})."
        tool_calls = hooks.tool_calls
    except Exception as e:
        # Auth, billing, a model that is not running: show it in the chat, not as a 500.
        response, tool_calls = f"Model call failed: {type(e).__name__}: {str(e)[:300]}", hooks.tool_calls
    finally:
        background.cancel()  # stop any analyst still working after an error: they cost tokens
        RUNNING.pop(session_id, None)

    return ChatResponse(response=response, session_id=session_id, tool_calls=tool_calls)


@app.get("/progress")
def progress(session_id: str):
    """While a chat request runs: how many Breakdown Analysts it started, and how many are done."""
    background = RUNNING.get(session_id)
    return background.progress() if background else {"started": 0, "done": 0}


@app.get("/changes")
def changes():
    """The flagged groups, for the cards. detect.py only: no model, so it's instant after the first call."""
    return flagged_changes()


@app.get("/charts")
def charts(dimension: str, group: str):
    """One flagged group's two charts, so the page can draw them before its analyst finishes."""
    specs = group_charts(dimension, group)
    if not specs:
        raise HTTPException(404, f"{dimension} / {group} isn't a flagged group")
    return specs


# One Breakdown Analyst run per group, shared by every click on its card
BRIEFS: dict[tuple[str, str], asyncio.Task] = {}


@app.get("/brief")
async def brief(dimension: str, group: str):
    """One card's brief: a Breakdown Analyst's finding on that group, and the group's charts."""
    charts = group_charts(dimension, group)
    if not charts:  # not a flagged group: don't start an agent on whatever the URL says
        raise HTTPException(404, f"{dimension} / {group} isn't a flagged group")
    key = (dimension, group)
    if key not in BRIEFS:
        BRIEFS[key] = asyncio.create_task(Runner.run(breakdown.breakdown_analyst, breakdown.task(dimension, group), max_turns=10))
    try:
        finding = (await BRIEFS[key]).final_output
    except Exception as e:
        BRIEFS.pop(key, None)  # don't keep a failure: the next click tries again
        return {"error": f"The analysis failed: {type(e).__name__}: {str(e)[:300]}", "charts": charts}
    if find_identifiers(finding.summary):  # the same check as on every chat answer
        return {"error": "The analysis included patient-identifying details, so it isn't shown.", "charts": charts}
    return {"finding": finding.model_dump(), "charts": charts}


@app.post("/clear")
async def clear(session_id: str | None = None):
    if session_id:
        await SQLiteSession(session_id, SESSIONS_DB).clear_session()
    return {"status": "ok"}


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8000)
