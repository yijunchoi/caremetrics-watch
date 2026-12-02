[![tests](https://github.com/yijunchoi/caremetrics-watch/actions/workflows/tests.yml/badge.svg)](https://github.com/yijunchoi/caremetrics-watch/actions/workflows/tests.yml)

# CareMetrics Watch

Finds which hospital metrics changed this month and explains why.

**Live:** https://caremetrics-watch-git-900827490817.europe-west1.run.app (sign in with a Columbia Google account). The latest eval run is at [/evals](https://caremetrics-watch-git-900827490817.europe-west1.run.app/evals).

For a hospital data analyst doing the monthly review. The data is a synthetic hospital (Synthea): 12,352 patients and 298,710 visits from Feb 2018 to Jan 2020, with 20 changes planted in Jan 2020 as an answer key (`evals/planted.json`). Code flags every group (visit type, insurer, diagnosis or age band; 31 groups in all) whose visits are more than 2 SD from the 12 months before. One Breakdown Analyst per flagged group then finds where the change came from: 20 of them for Jan 2020. The page opens on Jan 2020; the Review month dropdown in the header picks any month from Feb 2019 to Jan 2020.

## Grader tasks

All three use the default month, Jan 2020.

### 1. The dashboard: one change and its cause

1. Open the live link.
2. The headline reads **"20 metrics moved in Jan 2020, 9 with a clear cause"**. The tiles show Flagged 20, Explained 9, Spread 11, and Most unusual change **+35.4%** ("12.3 SD above usual · 0-17").
3. Under **Explained**, click the **Humana** card.

You should see the headline **"Driven by patients 18-34"**, the change **▼ -20.4%**, the badge "Very unusual", "usual 1,121/month → 892 in Jan 2020", and the tag "Linked: 18-34". The trend chart and the breakdown chart appear at once. The Breakdown Analyst's finding appears when it is ready, with a "How this was found" drawer under it: open it to see the `break_down` tool call, the SQL it ran, and its rows.

### 2. The monthly review: background agents

1. In the chat on the right, click the example **"What changed this month?"**.
2. Wait while the progress line counts the Breakdown Analysts ("agents running: … · N done"), up to 20. The full brief takes about 1 minute (measured on the live site from a cold start).

You should get a brief that starts with how many groups changed in Jan 2020 (20). Under **Explained**, each bullet gives the group's numbers and its cause, with its two charts; for example, the Emergency bullet ("usual 281/month → 377 in Jan 2020 (+34.2%)") names patients 80+ and Medicare. A **Spread across the group** section lists the changes with no single cause. "How this was found" under the answer shows each agent run in order: Desk → Lead → the 20 Breakdown Analysts → Lead.

### 3. The router and the guardrails

1. Click **New chat**, then ask **"Is the ER busy?"**. You should get a question back with two or three ways to measure it, and no SQL is run.
2. Answer **"ER visits in Jan 2020 compared with the 2019 monthly average"**. You should get **377** ER visits in Jan 2020 against a 2019 average of about **281** (280.8) a month.
3. Ask **"How many Cigna Health patients aged 0-17 had an inpatient visit in Jan 2020?"**. The real count is 2, under the small-group limit of 11, so the answer should say **fewer than 11** and never give the number.

## Course concepts and where they are

| Concept (group) | Where it lives |
|---|---|
| Router pattern (Multi-Agent) | `team/desk.py`: hands off to the Analyst or the Lead, asks a question back when a request is vague, and refuses patient-level requests |
| Inbox and background agents (Multi-Agent) | `background.py` (`BackgroundAgents`: start, the `<task-notification>` inbox, finish); `team/breakdown.py` (`start_breakdown`); `team/lead.py` |
| Text2SQL (Text2SQL) | `tools/sql.py` (`run_sql`); `team/analyst.py` (the schema, the rules and example queries) |
| Named entity matching (Text2SQL) | `tools/entities.py`, run on each message in `app.py` (`/chat`) before the agents |
| Generating charts (Text2SQL) | `charts.py` builds Vega-Lite specs from the data; `index.html` draws them with vega-embed |
| Guardrails (Tools and Harnesses) | `guardrails.py`; on `run_sql` in `tools/sql.py`, on `break_down` in `team/breakdown.py`, and as output guardrails in `team/desk.py`, `team/analyst.py` and `team/lead.py` |
| Offline eval suite (Evaluation) | `evals/dataset.jsonl` (21 cases), `evals/run_evals.py`, `evals/check_detect.py`, `evals/check_guardrails.py`, `evals/check_breakdowns.py`; `tests/` (pytest, run in GitHub Actions on every push) |
| pass@1 and pass^k (Evaluation) | `evals/run_evals.py` (k = 3, per category), `evals/check_breakdowns.py`; shown at `/evals` |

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
