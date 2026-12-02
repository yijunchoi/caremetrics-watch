"""usage.add_up: adding up the usage of several agent runs. Fake usage objects: no model calls."""

from types import SimpleNamespace

from agents.usage import Usage

from usage import add_up


def fake(requests, input_tokens, output_tokens):
    """A run's usage, as result.context_wrapper.usage has it."""
    return SimpleNamespace(requests=requests, input_tokens=input_tokens, output_tokens=output_tokens,
                           total_tokens=input_tokens + output_tokens)


def test_adds_up_every_run():
    # The Desk and the Lead (one run), two Breakdown Analysts, the Lead again
    runs = [fake(3, 9_000, 400), fake(2, 6_000, 300), fake(2, 6_500, 350), fake(1, 12_000, 900)]
    assert add_up(runs) == {"runs": 4, "requests": 8, "input_tokens": 33_500, "output_tokens": 1_950,
                            "total_tokens": 35_450}


def test_no_runs_is_all_zeros():
    assert add_up([]) == {"runs": 0, "requests": 0, "input_tokens": 0, "output_tokens": 0, "total_tokens": 0}


def test_takes_the_sdks_usage():
    usage = Usage(requests=1, input_tokens=120, output_tokens=30, total_tokens=150)
    assert add_up([usage, usage]) == {"runs": 2, "requests": 2, "input_tokens": 240, "output_tokens": 60,
                                      "total_tokens": 300}
