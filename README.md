[![tests](https://github.com/yijunchoi/caremetrics-watch/actions/workflows/tests.yml/badge.svg)](https://github.com/yijunchoi/caremetrics-watch/actions/workflows/tests.yml)

# CareMetrics Watch

Finds which hospital metrics changed this month and explains why.

## Run

```
uv sync
uv run app.py              # http://127.0.0.1:8000, and /evals for the latest eval run
```

## Test

```
uv run pytest              # detection, guardrails, entity matching: no model calls
uv run python -m evals.run_evals    # the agent evals, k = 3: calls the models
```
