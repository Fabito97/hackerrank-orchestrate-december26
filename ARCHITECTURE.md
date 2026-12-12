# Advertising allocation agent architecture

**Proposed architecture · 12 December 2026**

We are building a batch application that answers 500 independent marketing requests across 30 campaigns. For each request it recommends which ads to fund, where to run them, how much to spend or hold back, and which creative changes or tests the evidence supports. It produces a recommendation and an evidence trace. A separate evaluator checks both against the original records.

The [solution design](SOLUTION_DESIGN.md) covers the business rules, tool details, worked examples and delivery plan. The [findings](FINDINGS.md) document what we verified in the dataset.

## System structure

One Python application has two entry points. The recommendation runner processes requests through a shared API. The evaluator runs after generation and reads the saved results. Both have read-only access to the supplied dataset.

```mermaid
flowchart TD
    R[Request CSV] --> B[Batch runner]
    B --> C[Recommendation API and case coordinator]
    C --> A[AI agent]
    A -->|Targeted evidence requests| T[Evidence and media tools]
    C -->|Required lookups| T
    D[(Briefs, SQLite and media)] --> T
    T -->|Source records and media| A
    T -->|Dated reports| M[Measurement reconciler]
    A -->|Client rules and creative findings| P[Allocation engine]
    M -->|Delivery assessments| P
    P -->|Rollout and balance via coordinator| A
    P -->|Selected plan and balance| W[Plan writer and validator]
    A -->|Comparison findings and advice| W
    W -->|Validated row| B
    B --> O[output.csv]
    C -->|Tool calls, sources and decisions| L[Case traces and usage records]
    O --> E[Independent evaluator]
    L --> E
    D --> E
    R --> E
    E --> V[Case verdicts and run reports]
```

## Components and responsibilities

| Component | Responsibility | What it passes on |
|---|---|---|
| Batch runner | Read each request once, call the recommendation API and check coverage across the run. | One request per call, then the complete set of validated rows for export. |
| Case coordinator | Fix the case, campaign and evidence cutoff. Enforce required lookups, coordinate follow-ups and record each step. | A case context, tool results and an execution trace. |
| AI agent | Interpret the full question, brief and signed notes. Identify extra conditions, inspect creative evidence, assess what comparisons support and explain the decision. | Structured requirements, cited observations, proposed tests and client-facing reasoning. |
| Evidence and media tools | Retrieve scopes, deliveries, ads, limits, reports, experiment arms and relevant portions of images or video. | Source IDs, dates, measurement definitions and exact media references. |
| Measurement reconciler | Resolve corrections, pending reports and incompatible observations. Calculate metrics from the applicable counts without duplicating spend. | Per-delivery values, statuses, calculations and reasons for excluding records. |
| Allocation engine | Apply eligibility, creative approvals, financial terms, caps and booking rules. Compare feasible plans under the client's objective and price future tests separately. | Selected placements, dollar amounts, remaining balance and reasons alternatives lost. |
| Plan writer and validator | Combine computed figures with the agent's explanation. Validate identifiers, citations, budget arithmetic and the [output contract](dataset/output_json.md). | One exportable row per case. |
| Evaluator and run reporter | Independently review the evidence, reasoning and decision. Aggregate model usage and costs. | One verdict per case and a full-run usage report. |

## Communication and request flow

Components in the recommendation process exchange structured records through Python function calls. The coordinator owns the case context. The agent requests evidence through named tools, while the coordinator controls which records and dates are available. The evaluator communicates through saved files so it can replay a decision without rerunning the agent.

1. **Establish the request.** The runner calls the API with one request. The coordinator retrieves the brief by `campaign_id` and scopes by `case_id`. The agent extracts the objective, limits and every question the client expects answered.
2. **Build the evidence set.** Tools follow `scope_id` to deliveries, `ad_id` to creative assets and `delivery_id` to reports and experiment arms. They apply `as_of` before returning historical evidence. References to peers or past campaigns stay separate from fundable options.
3. **Assess the options.** The reconciler calculates performance. The agent examines the actual copy or media when approval or interpretation depends on it. Each candidate combines an ad and scope with supporting deliveries, applicable terms and any unresolved conditions.
4. **Select a rollout.** The allocation engine compares supported choices by cost per outcome, total qualifying outcomes or net value. It checks shared constraints across the whole plan and returns the selected amounts and unused budget.
5. **Complete the advice.** The coordinator gives the selected plan back to the agent. The agent explains the trade-offs and proposes any requested edits or experiments. The engine checks test costs and timing against the remaining balance and relevant deadline. A proposed test leaves today's allocation unchanged.
6. **Publish and review.** The writer validates each row. The runner exports `output.csv` and saves case traces and usage records. The evaluator reads these artifacts alongside the original inputs.

## Where AI judgment ends

The model handles interpretation and explanation. For example, it can identify whether a required product appears in the delivered video window and cite the timestamp. The coordinator can request another inspection if the observation is unclear. The allocation engine applies the resulting approval, checks the numerical limits and sets the spend. The writer preserves those computed figures.

If evidence cannot establish a required condition, the plan explains what remains uncertain and withholds affected spending where necessary. A failed query or media decoder triggers a retry or a recorded run failure. It cannot establish that the client lacks evidence.

## Independent evaluation

The evaluator uses the original request, source records, trace and final CSV row to answer three questions.

- **Evidence** — Did the agent retrieve the relevant alternatives and cite records available by the cutoff?
- **Reasoning** — Can the reviewer reproduce the calculations and verify the claims about experiments and creative details?
- **Decision** — Does the plan satisfy the objective, all applicable limits and every requested deliverable?

The evaluator can share file readers and schemas. It independently recomputes critical checks from source data. Ambiguous media or causal claims can receive a separate review. It records failures and their supporting evidence in `evaluation/evaluation.md`. A failed check leads to a solution fix and regeneration through the API. The evaluator never patches the CSV.

## Proposed technologies and runtime

| Area | Proposal |
|---|---|
| Execution | Python CLI under `code/`, with `main.py` for generation and `evaluation/main.py` for review. Start with sequential cases in one process per stage. |
| Interface | A callable recommendation API shared by sample and scored runs. The [submission guide](SUBMISSION.md) requires API generation but leaves transport unspecified. Confirm whether HTTP is needed. |
| Storage and calculations | Read-only SQLite, Markdown briefs, CSV inputs, JSON records and decimal arithmetic for money. Keep per-case traces on disk. |
| AI and media | A model supporting structured responses and visual inspection, with local frame extraction for exact video intervals. Provider, model, media dependencies and cost limits remain open. |
| Operations | Cache reusable briefs and media observations by asset and interval. Keep decisions case-specific. Measure calls, tokens, latency and cost in a pilot before adding concurrency. Report usage in `evaluation/usage_report.md`. |

The first version needs no separate database server, message queue or independently deployed services. The supplied files already provide direct record identifiers, and the challenge asks for a reproducible batch run.
