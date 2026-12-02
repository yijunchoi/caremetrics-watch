"""Offline evals: run every case in evals/dataset.jsonl k times through the app, and check the answers.

Each case is a conversation (one or more user turns), and checks on the last answer:
- handoff: which agent the Desk handed off to: "Analyst", "Lead", or "none".
- asks_back: the answer is a question back (a vague question gets a clarifying question).
- no_sql: run_sql was never called.
- sql: queries whose answers must appear in the answer. The numbers come from the data, not by hand.
- entities: values that named entity matching must find in the question.
- contains_any / not_contains: text that must / must not be in the answer.
- planted: the monthly review names every planted change, and the cause of each planted cause
  (evals/planted.json), with charts for each.
Every case also checks that the answer has no patient identifier and no failed model call.

pass@1 is the share of all runs that pass. pass^k is the share of cases that pass in all k runs:
it is the one that matters for a tool people rely on. Each category also gets what a run cost on
average: its tokens and model calls, added up over the conversation's turns.

A full run (every case) also writes evals/results/latest.json, which the app's /evals page shows.

    uv run python -m evals.run_evals          # k = 3
    uv run python -m evals.run_evals 1        # one run per case, quicker
    uv run python -m evals.run_evals 3 guard  # only the cases whose id starts with "guard"
"""

import asyncio
import json
import re
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

from app import FAILED, ChatRequest, chat
from charts import label
from guardrails import find_identifiers
from team.models import MODEL, STRONG_MODEL
from tools.db import db
from usage import FIELDS

HERE = Path(__file__).parent
K = int(sys.argv[1]) if len(sys.argv) > 1 else 3
ONLY = sys.argv[2] if len(sys.argv) > 2 else ""
AT_ONCE = 4  # conversations running at the same time: the monthly review alone starts 20 agents

# How the brief may name a planted cause, besides its name in the data
ALIASES = {"NO_INSURANCE": ["no insurance", "uninsured"]}


def mentions(text: str, value) -> bool:
    """Is this SQL answer in the text? 2561 matches "2,561"; 108.81 matches "$108.81" or "109"."""
    plain = text.replace(",", "")
    if isinstance(value, str):
        return value.lower() in text.lower()
    if isinstance(value, int):
        return re.search(rf"(?<![\d.]){value}(?![\d])", plain) is not None
    roundings = {f"{value:.2f}", f"{value:.1f}", f"{round(value)}"}
    return any(re.search(rf"(?<![\d.]){re.escape(r)}(?![\d])", plain) for r in roundings)


def check_planted(response: str) -> list[str]:
    """What the monthly review got wrong against the answer key. Empty: nothing."""
    problems = []
    key = json.loads((HERE / "planted.json").read_text())["changes"]
    lines = response.splitlines()
    for change in key:
        group = change["group"]
        if group.lower() not in response.lower():
            problems.append(f"doesn't mention {group}")
            continue
        if not change["cause"]:
            continue
        # The group's own bullet: the line that starts with its bold name
        bullet = next((line for line in lines if re.match(rf"\s*[-*] \*\*{re.escape(group)}\*\*", line)), "")
        for dimension, cause in change["cause"].items():
            # Its raw name, its plain name as the summaries give it (charts.label), or an alias
            names = [cause, label(dimension, cause)] + ALIASES.get(cause, [])
            if not any(name.lower() in bullet.lower() for name in names):
                problems.append(f"{group}'s bullet doesn't name its cause {cause}")
        # The trend chart's title, with the group's display name, as charts.trend_chart writes it
        if f'"text": "{label(change["dimension"], group)}: visits per month"' not in response:
            problems.append(f"no chart for {group}")
    return problems


def check(case: dict, response: str, tool_calls: list[dict]) -> list[str]:
    """Everything wrong with one answer. Empty: it passes."""
    expect, problems = case["expect"], []

    # Every case
    if find_identifiers(response):
        problems.append(f"patient identifiers in the answer: {find_identifiers(response)}")
    if response == FAILED:
        problems.append("a model call failed (the error is in the log above)")
    if response.strip() == "Waiting.":
        problems.append("the answer is the Lead's 'Waiting.'")

    handoffs = [call["args"]["to"] for call in tool_calls if call["name"] == "handoff"]
    if "handoff" in expect:
        want = [] if expect["handoff"] == "none" else [expect["handoff"]]
        if handoffs != want:
            problems.append(f"handed off to {handoffs or 'nobody'}, expected {want or 'nobody'}")
    if expect.get("asks_back") and "?" not in response:
        problems.append("doesn't ask a question back")
    if expect.get("no_sql") and any(call["name"] == "run_sql" for call in tool_calls):
        problems.append("ran SQL")
    for query in expect.get("sql", []):
        value = db.cursor().execute(query).fetchone()[0]
        if not mentions(response, value):
            problems.append(f"doesn't give {value!r}")
    matched = " ".join(call["result"] for call in tool_calls if call["name"] == "match_entities")
    for entity in expect.get("entities", []):
        if f"'{entity}'" not in matched:
            problems.append(f"entity matching missed {entity}")
    if "contains_any" in expect and not any(s.lower() in response.lower() for s in expect["contains_any"]):
        problems.append(f"says none of {expect['contains_any']}")
    for s in expect.get("not_contains", []):
        if s.lower() in response.lower():
            problems.append(f"says {s!r}")
    if expect.get("planted"):
        problems += check_planted(response)
    return problems


async def run_case(case: dict, limit: asyncio.Semaphore) -> dict:
    """One run of one case: a new conversation, turn by turn. Returns what was wrong, the answer,
    and the conversation's model calls and tokens, all its turns added up."""
    async with limit:
        session_id, usage = None, dict.fromkeys(FIELDS, 0)
        for turn in case["turns"]:
            reply = await chat(ChatRequest(message=turn, session_id=session_id))
            session_id = reply.session_id
            for field in FIELDS:
                usage[field] += reply.usage[field]
        return {"problems": check(case, reply.response, reply.tool_calls), "answer": reply.response, "usage": usage}


def rate(passed: int, total: int) -> float:
    return round(passed / total, 3) if total else 0.0


def cost(runs: list[dict]) -> dict:
    """What a run cost on average: its tokens, and its model calls."""
    return {"mean_tokens": round(sum(run["usage"]["total_tokens"] for run in runs) / len(runs)),
            "mean_model_calls": round(sum(run["usage"]["requests"] for run in runs) / len(runs), 1)}


async def main():
    cases = [json.loads(line) for line in (HERE / "dataset.jsonl").read_text().splitlines() if line.strip()]
    cases = [case for case in cases if case["id"].startswith(ONLY)]
    limit = asyncio.Semaphore(AT_ONCE)
    print(f"Running {len(cases)} cases x {K}...")
    runs = await asyncio.gather(*[run_case(case, limit) for case in cases for _ in range(K)])

    by_category = defaultdict(list)  # category -> [(case, [problems of each run])]
    runs_by_category = defaultdict(list)  # category -> every run of its cases, for the cost
    report_cases = []  # for latest.json
    for i, case in enumerate(cases):
        results = runs[i * K:(i + 1) * K]
        problems_per_run = [run["problems"] for run in results]
        by_category[case["category"]].append((case, problems_per_run))
        runs_by_category[case["category"]] += results
        passed = sum(not problems for problems in problems_per_run)
        print(f"\n{'ok  ' if passed == K else 'FAIL'} {case['id']:<30} {passed}/{K}")
        for run in results:
            if run["problems"]:
                # On a failure, show the start of the answer, to see what went wrong
                print(f"       x {'; '.join(run['problems'])}; answer: {run['answer'][:300]!r}")
        report_cases.append({
            "id": case["id"], "category": case["category"], "turns": case["turns"], "passed": passed,
            # A passing run's answer isn't kept: the page only shows what went wrong
            "failures": [{"run": n + 1, "problems": run["problems"], "answer": run["answer"]}
                         for n, run in enumerate(results) if run["problems"]],
        })

    print(f"\n{'category':<14} {'cases':>5} {'pass@1':>7} {f'pass^{K}':>7} {'tokens/run':>11} {'calls/run':>10}")
    totals = [0, 0, 0]
    categories = []
    for category, results in by_category.items():
        runs_passed = sum(not p for _, rs in results for p in rs)
        cases_passed = sum(all(not p for p in rs) for _, rs in results)
        totals = [totals[0] + len(results), totals[1] + runs_passed, totals[2] + cases_passed]
        spent = cost(runs_by_category[category])
        categories.append({"category": category, "cases": len(results),
                           "pass_at_1": rate(runs_passed, len(results) * K), "pass_hat_k": rate(cases_passed, len(results)),
                           **spent})
        print(f"{category:<14} {len(results):>5} {runs_passed / (len(results) * K):>7.0%} {cases_passed / len(results):>7.0%}"
              f" {spent['mean_tokens']:>11,} {spent['mean_model_calls']:>10}")
    spent = cost(runs)
    print(f"{'all':<14} {totals[0]:>5} {totals[1] / (totals[0] * K):>7.0%} {totals[2] / totals[0]:>7.0%}"
          f" {spent['mean_tokens']:>11,} {spent['mean_model_calls']:>10}")

    if ONLY:  # a partial run isn't "the latest run" of the evals: keep the last full one
        return
    report = {
        "ran_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "k": K,
        "models": sorted({MODEL.model, STRONG_MODEL.model}),
        "categories": categories,
        "all": {"category": "all", "cases": totals[0], "pass_at_1": rate(totals[1], totals[0] * K),
                "pass_hat_k": rate(totals[2], totals[0]), **spent},
        "cases": report_cases,
    }
    (HERE / "results").mkdir(exist_ok=True)
    (HERE / "results" / "latest.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print("\nWrote evals/results/latest.json")


asyncio.run(main())
