# CareMetrics Watch: Design


## 1. User story

The target user is a data analyst at a hospital who produces a report each month on total number of visits, split a number of ways (for example by type of visit, payers, principal diagnoses, broad age bands). They would look for large month-on-month movements in any of these and want to establish the reason. Therefore, as a data analyst producing this report to senior management, I want to be alerted to abnormal movements and be able to establish the cause, so that I can report on them in a timely fashion, rather than trawling through data.


## 2. Design

For all 31 groups, the month under review is compared with the distribution over the previous 12 months, and flagged if more than 2 SDs away from the 12 month average. So this is equivalent to standard control charts. 'detect.py' therefore returns a list of groups which are "abnormal." No agents are called at this point.

There were 20 groups "abnormal" in January 2020. A Breakdown Analyst is therefore called for each. Once complete, they write into the Lead Agent's inbox giving the reason for change and the components making up that group which account for the movement. They all use the 'break_down' tool. Once all have reported, the Lead summarizes the causes, and code adds 2 relevant charts for each group.

Further questions can be asked by the user via the chat box. Any names in the question are checked to make sure they correspond to items in the database. The Desk routes to the Lead to answer questions about causes of movements in the current month, or to the Analyst to answer other specific data questions (using text2sql). It may prompt the user to rephrase or be more specific. There are various guardrails; in particular no write functions, no individual patient information (for example name, SSN, medical record number) and no counts if the applicable number of patients is under 11.

None of the agents have any write capability. DuckDB is also set to read only, and cannot read local files or access the internet. The Desk and Analyst use 3.5 Flash-Lite, and Lead and Breakdowns use 3.5 Flash. This is deployed on Cloud Run and calls models via Vertex.


## 3. Evaluation

The test data is a synthetic Synthea hospital (Feb 2018 to Jan 2020), with 20 changes planted in Jan 2020 and none in 2019, so the right answers are known. As expected, the detector picked up all 20 groups changing in Jan 2020, and none incorrectly. Across Feb to Dec 2019 there were 32 false alarms, of which 8 were at more than 3 SD. The 20 Breakdown Analysts were each run 3 times. In each of the 60 cases they correctly identified the components giving rise to the change (pass^3). The user asked 21 questions, each repeated 3 times. All answered correctly (checked with a "gold" standard SQL query). With only 21 questions, the margin of error at 95% confidence would be about ±22 points.


## 4. Token cost

Pricing information taken from Vertex AI Pricing (Dec 3, 2026). Input and output costs per million tokens are: Flash $1.50 and $9.00; Flash-Lite $0.30 and $2.50. Output tokens include the model's "thought."

For the monthly report, total tokens used was around 115,000 over 45 calls, predominantly with Flash, i.e. ~$0.56. Each of the individual cards' findings took around 5,000 tokens in 2 calls to Flash, i.e. ~$0.02. An individual question to the chat used around 4,000 tokens, in 3 calls to Flash-Lite, i.e. ~$0.002.


## 5. Metrics at scale

For quality, I would track the number and proportion that the user overrides, deeming no significant reason for change; number the user accepts as a valid reason; and pass^k against known answers. Regarding speed, it would be overall time to produce all the summaries, time for longest running Breakdown. In terms of cost, I'd track total tokens, cost in dollars to produce the report and per additional question and cache hit rate. For safety, I would track the number of times and type of various guardrails.


## 6. Risks

The Lead would be resumed every time an individual Breakdown finished. If not all had finished it would return "Waiting..." to the user. Therefore, it is only resumed when all are complete, and "Waiting..." would be treated as an error by the evals.

3.5 Flash-Lite had a tendency to loop on the break_down call, and to consider any spread as a sufficient "explanation". So the Lead and all Breakdowns now use 3.5 Flash, at additional cost. 60 out of 60 are now satisfactory.

I wasn't sure a 2 SD rule would be strict enough. With a 2 SD cut off there are about 3 false alarms per month in 2019, and these show on the screen. It was still perfect on the month that mattered, catching all 20 planted changes in Jan 2020 with no false alarms. A multiple-testing correction could be the next step.

It is possible that information on very small numbers of patients could be output. Originally the text of 1 of the guardrails referred to the small number, so it was possible for that to be output. This has been removed.