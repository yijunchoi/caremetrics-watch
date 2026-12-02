"""Background agents: sub-agents that work while the agent that started them keeps going.

Copied from the wikipedia-deck-researchers starter (Claude Code's pattern). The Lead starts
one Breakdown Analyst per flagged group, and hears back from each through its inbox.
"""

import asyncio

from agents import Agent, Runner, RunHooks
from pydantic import BaseModel


def notification(agent_id: str, description: str, run: asyncio.Task) -> str:
    """The message the main agent gets when a background agent stops, in Claude Code's format."""
    if run.cancelled():
        status, summary, result = "stopped", f'Agent "{description}" was stopped', ""
    elif run.exception():
        status, summary, result = "failed", f'Agent "{description}" failed: {run.exception()}', ""
    else:
        status, summary, result = "completed", f'Agent "{description}" completed', run.result().final_output
        if isinstance(result, BaseModel):  # a structured answer: send it as JSON
            result = result.model_dump_json()
    print(f"{agent_id}: {summary}")  # one line per sub-agent in the server log (Cloud Run's logs)
    return (
        f"<task-notification>\n<task-id>{agent_id}</task-id>\n<status>{status}</status>\n"
        f"<summary>{summary}</summary>\n<result>{result}</result>\n</task-notification>"
    )


class BackgroundAgents:
    """Sub-agents that work while the agent that started them keeps going, as in Claude Code.

    Pass this object as the run's context, and call start() from an async tool: the SDK runs a sync
    tool in a worker thread, which has no event loop to start a run on. start() returns at once.
    The main agent's turn can end while sub-agents work. Each sub-agent that stops puts a
    <task-notification> message in the inbox, and finish() wakes the main agent with all of them
    once the last one is in.

    It also carries the month under review ('2020-01'), so every agent and tool in the run, the
    sub-agents too, works on the same month: tools read ctx.context.month, and the model never
    has to pass it.

    usages: the usage (model calls and tokens) of every run in the request that ended: each
    sub-agent's, each finish() turn's, and the first run's, which app.py adds. usage.add_up
    adds them together.
    """

    def __init__(self, hooks: RunHooks, month: str):
        self.hooks = hooks
        self.month = month
        self.runs: list[asyncio.Task] = []
        self.inbox: asyncio.Queue[str] = asyncio.Queue()  # each sub-agent's notification, for the main agent
        self.unread = 0  # notifications the main agent hasn't read, counting sub-agents that haven't stopped
        self.usages = []  # each ended run's result.context_wrapper.usage

    def start(self, agent: Agent, prompt: str, description: str) -> str:
        """Start agent on prompt in the background. Returns the message for the tool to return."""
        agent_id = f"agent-{len(self.runs) + 1}"
        # A numbered copy, so the page can tell the runs apart
        agent = agent.clone(name=f"{agent.name} {len(self.runs) + 1}")
        # create_task, not await: the run starts now, and start() returns without waiting for it
        run = asyncio.create_task(Runner.run(agent, prompt, context=self, hooks=self.hooks, max_turns=10))
        # When the run stops, however it stops, keep its usage and queue its notification
        run.add_done_callback(lambda run: self.stopped(run, agent_id, description))
        self.runs.append(run)
        self.unread += 1
        return (
            f"Async agent launched successfully.\nagent_id: {agent_id}\nThe agent is working in the background. "
            "You will be notified automatically when it completes. Don't wait for it or check on it."
        )

    def stopped(self, run: asyncio.Task, agent_id: str, description: str) -> None:
        """A sub-agent's run stopped. A stopped or failed run has no result, so no usage to keep."""
        if not run.cancelled() and not run.exception():
            self.usages.append(run.result().context_wrapper.usage)
        self.inbox.put_nowait(notification(agent_id, description, run))

    async def finish(self, result, max_turns: int = 20):
        """Wait for every sub-agent the run started, then give it one more turn with all their notifications.

        result is the run's first turn. Its agent (result.last_agent: the Lead, after the Desk hands
        off) is woken once, when the last sub-agent stops, not once per notification: an agent woken
        early has nothing to say but "still waiting", and that must never be the answer.
        Returns the last turn's result, or result itself if no sub-agent was started.
        """
        while self.unread:
            # One notification per sub-agent still out: this waits until the last one stops.
            messages = [await self.inbox.get() for _ in range(self.unread)]
            self.unread = 0
            history = result.to_input_list() + [{"role": "user", "content": message} for message in messages]
            result = await Runner.run(result.last_agent, history, context=self, hooks=self.hooks, max_turns=max_turns)
            self.usages.append(result.context_wrapper.usage)
        return result

    def progress(self) -> dict:
        """How many sub-agents were started and how many have stopped, for the page's progress line."""
        return {"started": len(self.runs), "done": sum(run.done() for run in self.runs)}

    def cancel(self) -> None:
        for run in self.runs:
            run.cancel()
