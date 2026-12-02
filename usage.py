"""Token use: what the model calls of a task cost, added up over its agent runs.

Every Runner.run returns a RunResult, and result.context_wrapper.usage counts that run's model
calls (requests) and tokens. A chat answer can be many runs: the Desk and the Lead, one per
Breakdown Analyst in the background, and the Lead again at the end. add_up adds them together.
"""

FIELDS = ("requests", "input_tokens", "output_tokens", "total_tokens")


def add_up(usages) -> dict:
    """The usage of several agent runs, added up, and how many runs there were.

    Each usage is the SDK's Usage, or anything else with the same four fields.
    """
    total = {"runs": 0} | dict.fromkeys(FIELDS, 0)
    for usage in usages:
        total["runs"] += 1
        for field in FIELDS:
            total[field] += getattr(usage, field)
    return total
