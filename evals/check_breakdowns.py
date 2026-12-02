"""Check the Breakdown Analysts against the causes in evals/planted.json.

Starts one Breakdown Analyst in the background per flagged group, k times each, and waits for
all of them. A run is right when:
1. it reports every segment of the planted cause (none, when the key says null), and
2. any other segment it reports really explains the change in the data (detect.explaining_segments).
   Plants have side effects: the Humana drop was all 18-34 visits, so Humana also explains much of
   the 18-34 drop. Those segments are right answers the key doesn't list; they print as "extra".
A group passes only if all k runs are right: pass^k. pass@1 is the share of all runs that are right.
Writes evals/results/breakdowns.json, which the /evals page shows.

    uv run python -m evals.check_breakdowns        # k = 3
    uv run python -m evals.check_breakdowns 1      # one run per group, quicker
"""

import asyncio
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from agents import RunHooks

from background import BackgroundAgents
from detect import break_down, detect, explaining_segments
from team import breakdown
from team.models import STRONG_MODEL  # the Breakdown Analyst's model
from tools.db import db

ROOT = Path(__file__).parent.parent
K = int(sys.argv[1]) if len(sys.argv) > 1 else 3


def text(segments: set) -> str:
    return " + ".join(f"{d}={s}" for d, s in sorted(segments)) or "none"


def listed(segments: set) -> list[str]:
    """For the JSON: ["age_band=80+", "insurer=Medicare"]."""
    return [f"{d}={s}" for d, s in sorted(segments)]


async def main():
    key = json.loads((ROOT / "evals" / "planted.json").read_text())
    causes = {(c["dimension"], c["group"]): c["cause"] or {} for c in key["changes"]}
    month = key["month"]  # the month the changes were planted in, '2020-01'
    flagged = [(r["dimension"], r["group"]) for r in detect(db.cursor(), month) if r["flagged"]]

    # Start every run in the background at once, then wait for them all.
    background = BackgroundAgents(RunHooks(), month)
    jobs = []
    for dimension, group in flagged:
        for _ in range(K):
            breakdown.start(background, dimension, group)
            jobs.append((dimension, group))
    print(f"Started {len(jobs)} Breakdown Analysts ({len(flagged)} flagged groups x {K})...")
    results = await asyncio.gather(*background.runs, return_exceptions=True)

    passed, runs_right, groups = 0, 0, []  # groups: what breakdowns.json keeps for each group
    for dimension, group in flagged:
        planted = set(causes.get((dimension, group), {}).items())  # an unplanted group has no cause
        in_data = explaining_segments(break_down(db.cursor(), dimension, group, month))
        allowed = planted | in_data

        lines, ok, runs = [], True, []
        for job, result in zip(jobs, results):
            if job != (dimension, group):
                continue
            if isinstance(result, Exception):
                ok = False
                lines.append(f"x failed: {type(result).__name__}")
                runs.append({"segments": [], "extra": [], "right": False, "error": type(result).__name__})
                continue
            got = {(s.dimension, s.segment) for s in result.final_output.explained_by}
            right = planted <= got <= allowed
            ok &= right
            runs_right += right
            extra = got - planted
            runs.append({"segments": listed(got), "extra": listed(extra), "right": right})
            lines.append(f"{'=' if right else 'x'} {text(got)}" + (f"   (extra: {text(extra)})" if extra else ""))
        passed += ok
        groups.append({"dimension": dimension, "group": group, "planted_cause": listed(planted),
                       "in_the_data": listed(in_data), "runs": runs, "passed": ok})
        print(f"\n{'ok  ' if ok else 'FAIL'} {dimension} / {group}")
        print(f"       planted: {text(planted)}   in the data: {text(in_data)}")
        for line in lines:
            print(f"       {line}")

    print(f"\npass^{K}: {passed} of {len(flagged)} groups right in all {K} runs")
    print("PASS" if passed == len(flagged) else "FAIL")

    report = {
        "ran_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "k": K, "month": month,
        "model": STRONG_MODEL.model, "groups": len(flagged), "runs": len(jobs),
        "pass_at_1": round(runs_right / len(jobs), 3), "pass_hat_k": round(passed / len(flagged), 3),
        "results": groups,
    }
    (ROOT / "evals" / "results").mkdir(exist_ok=True)
    (ROOT / "evals" / "results" / "breakdowns.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print("Wrote evals/results/breakdowns.json")


asyncio.run(main())
