[![tests](https://github.com/yijunchoi/caremetrics-watch/actions/workflows/tests.yml/badge.svg)](https://github.com/yijunchoi/caremetrics-watch/actions/workflows/tests.yml)

# CareMetrics Watch

This is an agentic monitoring tool that detects unusual monthly shifts in hospital visit volumes and attributes each shift to the patient segments that drove it.

**Live:** https://caremetrics-watch-git-900827490817.europe-west1.run.app (sign in with a Columbia account). The latest evaluation results are at [/evals](https://caremetrics-watch-git-900827490817.europe-west1.run.app/evals): the chat evals, the change detector, and the Breakdown Analysts.

## What it does

CareMetrics Watch is built for a hospital data analyst conducting the monthly review for the hospital's operations and leadership.

- **Detect (code)** It contrasts the month being evaluated against the preceding 12 months for 31 sets of visits, classified by visit type, insurance, diagnosis and age range, and marks as unusual any set that is more than 2 standard deviations away. Sets that average fewer than 50 visits a month are skipped, which leaves 31: 6 visit types, 10 insurers, 6 age ranges and 9 diagnoses
- **Explain (agents)** One Breakdown Analyst per flagged set operates in the background and breaks down the deviation across all other dimensions and identifies the segment causing it and its share of the deviation compared to its normal share of visits
- **Answer (agents)** The chat answers follow-up questions using Text2SQL and graphs, with guardrails that allow only read-only SQL and block patient identifiers and any group below 11 patients.

This dataset is a synthetic hospital (Synthea): 12,352 patients and 298,710 visits from February 2018 to January 2020. There are 20 changes seeded in January 2020 as an answer key (`evals/planted.json`) so that every result can be checked. The dashboard opens on January 2020; the Review month drop-down menu in the header chooses any month between February 2019 and January 2020.

## Tasks to try

All three use the default month of January 2020:

### 1. The dashboard: one change and its cause

1. Click on the live link.
2. The title is **"20 metrics moved in Jan 2020, 9 with a clear cause"**. The line under it says that with 31 groups and a 2 SD rule, about 3 flags a month appear by chance. The cards are Flagged 20, Explained 9, Spread 11, and Most unusual change **+35.4%** ("12.3 SD above usual · 0-17")
3. Under **Explained**, click on **Humana** card.

You should get **"Driven by patients 18-34"** as the title, the change **▼ -20.4%**, the badge "Very unusual", "usual 1,121/month → 892 in Jan 2020", and the tag "Linked: 18-34". The trend chart and the breakdown chart appear at once. The Breakdown Analyst's finding pops up when ready, with the **How this was found** drawer right under it, which you can open to see the `break_down` call and its SQL and rows.

4. Click **Ask about this**. The chat asks **"Show monthly Humana visits by age group from Jan 2019 to Jan 2020."** and answers with the monthly counts: the 18-34 group holds at roughly 330 to 420 visits a month through 2019, then falls to 145 in Jan 2020.


### 2. The monthly review: background agents

1. From the right-hand side chat, pick the example called **"What changed this month?"**
2. Wait while the progress line counts the Breakdown Analysts as they finish (agents running: … · N done), up to 20. The full briefing will take about a minute to load on the live site.

You will get a briefing, which starts with the number of groups that changed in January 2020 (20). In the **Explained** section, each point contains the group’s numbers and the reason for that, with two charts as well; for example, the Emergency point ("usual 281/month → 377 in Jan 2020 (+34.2%)") mentions patients who are 80 years old and those with Medicare, and each is greater than the whole increase. There is a section called **Spread across the group**, where the changes are mentioned with no single cause.

Under the answer, the cost line shows about 22 agent runs · 45 model calls · 116k tokens (on a fresh run). In the **How this was found** section, there are approximately 23 steps in order: Desk → Lead → the 20 Breakdown Analysts → Lead. The two numbers differ because the Desk and the Lead's first turn happen in one run but count as two steps.


### 3. The router and the guardrails

1. Click **New chat**, then ask "Is the ER busy?". You'll get a question back asking you how to measure it (with a couple of options) and no SQL will be executed.
2. Answer "ER visits in Jan 2020 compared with the 2019 monthly average". You'll get 377 ER visits in Jan 2020 compared to the 2019 monthly average of about 281 (280.8) a month.
3. Ask "How many Cigna Health patients aged 0-17 had an inpatient visit in Jan 2020?" The actual number is 2 (under the small-group limit of 11) so the answer should say fewer than 11 and never give the number.

## Results

| What is measured | Result |
|---|---|
| Chat evals: 21 cases, k = 3 | pass@1 100%, pass^3 100% (margin of error about ±22 points at 21 cases) |
| Breakdown Analysts: 20 flagged groups, k = 3 | 60 of 60 runs name the planted cause; pass^3 100% |
| Detector, Jan 2020 | 20 of 20 planted changes flagged, no false alarms |
| Detector, Feb to Dec 2019 (nothing planted) | 32 chance flags in 341 group-months, 8 of them above 3 SD |
| Cost of one card's finding | about 2 model calls, about 4k tokens |
| Cost of the monthly review | about 45 model calls, about 116k tokens |

## Concepts used and the file where it lives

| Concept (group) | Where it lives |
|---|---|
| Router pattern (Multi-Agent) | `team/desk.py`: hands off to the Analyst or the Lead, asks a question back when a request is vague, and refuses patient level requests |
| Inbox and background agents (Multi-Agent) | `background.py` (`BackgroundAgents`: start, the `<task-notification>` inbox, finish); `team/breakdown.py` (`start_breakdown`); `team/lead.py` |
| Text2SQL (Text2SQL) | `tools/sql.py` (`run_sql`); `team/analyst.py` (the schema, the rules and example queries) |
| Named entity matching (Text2SQL) | `tools/entities.py`, run on each message in `app.py` (`/chat`) before the agents |
| Generating charts (Text2SQL) | `charts.py` builds Vega-Lite specs from the data; `index.html` draws them with vega-embed |
| Guardrails (Tools and Harnesses) | `guardrails.py`; on `run_sql` in `tools/sql.py`, on `break_down` in `team/breakdown.py`, and as output guardrails in `team/desk.py`, `team/analyst.py` and `team/lead.py` |
| Offline eval suite (Evaluation) | `evals/dataset.jsonl` (21 cases), `evals/run_evals.py`, `evals/check_detect.py`, `evals/check_detector.py`, `evals/check_guardrails.py`, `evals/check_breakdowns.py`; `tests/` (pytest, run in GitHub Actions on every push) |
| pass@1 and pass^k (Evaluation) | `evals/run_evals.py` (k = 3, per category), `evals/check_breakdowns.py`; shown at `/evals` |

Token and model-call counts for every answer come from `usage.py`; `app.py` shows them under each answer and in **How this was found**.

## Run
GCP project with billing enabled and the Vertex AI API turned on.

```
uv sync
gcloud auth application-default login
uv run app.py              # http://127.0.0.1:8000, and /evals for the latest results
```

## Test

```
uv run pytest                            # detection, guardrails, entity matching: no model calls
uv run python -m evals.check_detector    # the detector against the answer key: no model calls
uv run python -m evals.run_evals         # the chat evals, k = 3: calls the models
uv run python -m evals.check_breakdowns  # the 20 Breakdown Analysts, k = 3: calls the models
```
