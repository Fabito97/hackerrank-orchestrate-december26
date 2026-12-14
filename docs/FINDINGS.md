# Advertising allocation agent | Pre-implementation findings

12 December 2026 · Business and evidence review

For each client request, recommend **which ad to fund, where to run it, how much to commit now, and what evidence would change that decision**. The evaluator must be able to reconstruct the decision from the records available at the time. A correct allocation can still have an unsupported explanation.

Use the [challenge statement](../problem_statement.md) and [JSON field guide](../dataset/output_json.md) for the official contract. The classifications and reconciliation approach below describe our working interpretation. No scored run has been performed.

## 1. Read the request before ranking ads

The [500 scored requests](../dataset/marketing_requests.csv) cover 30 campaigns. A campaign provides shared context. Each case defines a separate decision with its own budget, cutoff, constraints and deliverables. Read the question alongside the structured fields. For example, case_36 gives product-specific contribution values in prose, and case_429 adds a separate zero-misroute rule.

| Objective | Cases | How to compare eligible choices |
|---|---:|---|
| `cost_per_outcome` | 418 | Minimize spend divided by qualifying outcomes. With zero outcomes, cost per acquisition is undefined. |
| `net_value` | 52 | Maximize contribution after applicable incentives and media spend. Check which costs the signed terms already include. |
| `max_confirmed_outcomes` | 30 | Maximize total qualifying outcomes within the allowed purchases. Use the requested forecast method and rounding where specified. |

There are 30 distinct success events and 33 secondary metrics. Of the 500 secondary limits, 490 are ceilings (`<=`) and 10 are floors (`>=`). Equality passes both. Check any additional requirements in the question.

### Decision families

The [case index](../request_classification.csv) assigns each request one main family for navigation. These are analyst labels. A request can require several kinds of work, and its objective applies across all of them.

| Family | Cases | Representative question |
|---|---:|---|
| Ad and market selection | 114 | Which delivery conditions explain the result? (case_49) |
| Capacity and bookings | 78 | Which ads share a cap? Which packages can coexist? (case_82, case_293) |
| Evidence readiness | 74 | Is a disappointing result a settled zero? (case_55) |
| Creative approval | 67 | Which portion of the video actually ran and meets approval? (case_391) |
| Completed experiments | 62 | Did the experiment isolate the claimed edit? (case_41) |
| Benchmarks | 57 | Is a historical or peer result comparable? (case_46, case_68) |
| Future creative and tests | 22 | Can the remaining budget fund a useful comparison? (case_153) |
| Contribution comparison | 15 | Which product yields more after applicable costs? (case_36) |
| Quality audits | 11 | Can unresolved checks change eligibility? (case_642, case_643) |

## 2. Follow the records

Each SQLite file under [dataset](../dataset/) contains a table of the same name. Start with the request and keep the identifiers throughout the review.

| Starting point | Lookup | Business meaning |
|---|---|---|
| `campaign_id` | [Campaign briefs](../dataset/campaign_briefs/) by ID inside the brief | Audience, overall goal and qualifying event |
| `case_id` | `case_scopes` | Market, audience, platform, placement, eligibility and scope cap |
| `scope_id` | `delivery_report` | Historical spend, date and engagement for each delivery |
| `ad_id` from delivery | `ads` → `media_path` | Copy, call to action, media and client or peer ownership |
| `scope_id` + `ad_id` | `ad_limits` | Applicable spend, capacity and account terms, including effective dates |
| `delivery_id` | `outcome_reports` | Intermediate activity and qualifying outcomes, including revisions |
| `delivery_id` | `secondary_reports` | Metric, numerator, denominator, review window and settlement |
| `delivery_id` | `ab_tests` → `comparison_id`, `arm_id` | Find both groups, assignment, changes and fixed conditions |
| `delivery_id` | `video_segment_metrics` | Timestamped engagement for portions of a video |

**Observed record counts.** There are 2,155 deliveries, 4,571 outcome rows across 2,155 delivery IDs, and 2,193 secondary rows across 2,096 delivery IDs. Secondary evidence can be absent. A single ad and scope can have several deliveries, as with ad_146 in scope_135 (delivery_536 and delivery_537).

## 3. Reconcile evidence before calculating performance

| Decision | Working rule and rationale |
|---|---|
| What was known? | Use `as_of` for historical evidence. Check delivery and publication dates. Apply terms effective for the decision window. A later `decision_deadline` does not make future evidence available. |
| What counts? | Match `success_event`, stage and measurement definition. A cart, install or draft can explain demand without qualifying as a sale or verified completion. |
| Which report governs? | Follow explicit client instructions, signed authority, replacement notes and matching windows. Use recency among comparable versions. Retain the reason for excluding each competing report. |
| What is uncertain? | Distinguish confirmed positive, confirmed zero, pending, missing, superseded and conflicting evidence. A settlement date alone supplies no final count. If unresolved evidence could change authorization, withhold the affected spend unless the request supports another decision rule. |
| What can be combined? | Resolve outcome and secondary rows separately per delivery before joining. Otherwise two rows on each side can repeat spend four times. Combine only distinct, comparable populations when permitted. Keep experimental groups and separately governed placements apart. |
| How are rates calculated? | Use total spend divided by total qualifying outcomes, or 100 × total numerator divided by total denominator for compatible pooled percentages. Preserve the report's denominator. Avoid averaging percentages or treating missing or zero denominators as a pass. |
| What can be purchased? | Check client ownership, eligibility, approved creative, secondary limits, minimum evidence, scope and ad caps, shared capacity, indivisible bookings and overlap. Compare feasible choices using the objective. Historical spend measures performance. The request budget funds future activity. |

### Cases that expose mistakes

- **Replacement after cutoff, case_247.** For delivery_1000, outcome-report_2056 recorded 140 verified publications on August 20. The August 27 cutoff excludes outcome-report_2059, a signed August 28 replacement with 70. Use 140 for the historical calculation. Never add the two snapshots.
- **Bounded uncertainty, cases 642 and 643.** Both Stripe requests specify 100 checkouts, two unresolved and a 2% ceiling. With zero known errors the range is 0–2%, which passes the worst-case check. With one known error it is 1–3%, which fails. This resolves one requirement only.
- **Shared cap, case_82.** The October 5 shared cap of $110 replaces $133 for the October 6 review. Apply it once across ad_135 and ad_136. The draft comparison remains a separate proposal.

## 4. Reconstruct a worked answer

In [sample request](../dataset/sample_marketing_requests.csv) case_01, Starbucks has $180, a June 5 cutoff and a 10% seven-day uninstall ceiling. Count first fulfilled app orders after an attributed install.

| Market and scope | Ad and delivery | Cost per order | Uninstalls | Allocation and reason |
|---|---|---:|---:|---|
| Boston, scope_110 | ad_13, delivery_01 | $6 | 12% | $0, exceeds ceiling |
| Boston, scope_110 | ad_12, delivery_02 | $9 | 4% | $55, ad-limit_01 restricts the $70 scope |
| Seattle, scope_29 | ad_13, delivery_03 | $6 | 3.33% | $110, scope cap |
| Seattle, scope_29 | ad_12, delivery_04 | $10 | Pending | $0, no settled rate by cutoff |

For delivery_03, $90 divided by 15 fulfilled orders (outcome-report_06) gives $6. The 30 installations (outcome-report_05) explain the denominator for the uninstall check, 1 of 30 (secondary-report_03). For delivery_04, secondary-report_04 was pending on June 5. The zero in secondary-report_05 arrived June 8.

The [worked plan](../dataset/sample_output.csv) commits $165 and leaves **$15 unallocated**. It separately proposes testing the phone shot at 00:03–00:04 as the opening (video-segment_02). The shot is a test idea. Its effect on fulfilled orders remains unproven.

Across all 37 worked plans, budgets reconciled and all 59 funded ad/scope pairs matched decision metrics and eligible campaign deliveries with outcome and secondary records. Two plans withheld all spend. These checks establish consistency of the links and arithmetic. Independent recalculation of every metric, creative claim and recommendation remains open.

## 5. Explain changes and tests

- For completed comparisons, report both groups, assignment, what changed, what stayed fixed, both metrics and the effect on today's decision. When multiple elements changed, limit the conclusion to the complete versions. Check both copy and audience settings for language claims.
- Inspect the actual served creative and cite the exact line, visible detail or timestamp from the original media. Include playback bounds when relevant. Use peer results as benchmarks only with comparable goals, audiences and windows. A peer detail can still inspire a test.
- For a future test, specify the change, control, fixed conditions and switching rule on both metrics. Check both arms, one-time fees, delivery and reporting time when applicable. In case_153, two $24 arms plus $12 setup require $60 after rollout. Proposed test costs do not reduce the reported unallocated rollout budget.

## 6. Implementation and evaluation checklist

1. Capture each obligation from the question and structured fields. Keep accepted and rejected record IDs, cutoff decisions, calculations and unresolved issues in the trace.
2. Generate one row per scored case through the API. Match the [header](../dataset/output.csv). Use arrays for allocations, decision metrics, creative recommendations, comparisons and evidence references. Use `[]` for empty arrays. Explain the decision in `rationale`. Reconcile `unallocated_budget_usd` to the case budget minus rollout allocations.
3. Independently check evidence, reasoning and decision. Recompute metrics from source rows, verify each material claim and confirm the answer covers every client question. Test the worked cases above before the full run.
4. Follow [submission instructions](../SUBMISSION.md). Include scored traces, one reasoned verdict per scored case in `evaluation/evaluation.md`, and model calls, tokens and costs for the final run in `evaluation/usage_report.md`. Keep the dataset intact. Fix discrepancies at the source and regenerate the CSV.

## Verification and gaps

### Claim-by-claim verification

| Claim | Status | Evidence / correction |
|---|---|---|
| `marketing_requests.csv` has 500 requests across 30 campaigns. | **Confirmed** | CSV count is 500; 500 distinct `case_id` values; 30 distinct `campaign_id` values. |
| Objectives are 418 cost, 52 net value, and 30 max-confirmed-outcomes cases. | **Confirmed** | Exact counts: 418 `cost_per_outcome`, 52 `net_value`, 30 `max_confirmed_outcomes`. |
| There are 30 success events and 33 secondary metrics. | **Confirmed** | 30 distinct `success_event` values and 33 distinct `secondary_metric` values. |
| Secondary limits are 490 ceilings and 10 floors. | **Confirmed** | 490 `<=` rows and 10 `>=` rows. |
| The nine decision-family counts are 114, 78, 74, 67, 62, 57, 22, 15, and 11. | **Confirmed** | `request_classification.csv` has 500 rows and exact counts matching each named family. These remain analyst labels, not an official challenge schema. |
| SQLite record counts are 2,155 deliveries, 4,571 outcome rows, and 2,193 secondary rows. | **Confirmed** | Direct table counts match. Outcome rows cover 2,155 distinct delivery IDs. Secondary rows cover 2,096 distinct delivery IDs, leaving 59 delivery IDs without a secondary report unless another state supplies one. |
| `ad_146` in `scope_135` has `delivery_536` and `delivery_537`. | **Confirmed** | Direct delivery lookup returns exactly those two rows, with spend `$528.08` and `$352.08` respectively. |
| The join chain campaign, case, scope, ad, delivery, outcome, secondary, limit, comparison and video is valid. | **Confirmed** | The authoritative identifiers are present on both sides of the stated joins. The workfile's one correction is that the join must remain delivery-level for outcome and secondary reconciliation; `outcome_reports` and `secondary_reports` are not one-row-per-delivery tables. |
| Case 247 uses `outcome-report_2056`'s 140, not the later replacement 70 or a sum of both. | **Confirmed** | `delivery_1000` has report 2056 (140, reported Aug 20) and report 2059 (70, reported Aug 28). Case 247's Aug 27 cutoff excludes 2059. A later report must not be added to the snapshot. |
| Case 82 uses the Oct 5 shared cap of $110 instead of the Oct 29-era $133 and applies it once across `ad_135` and `ad_136`. | **Confirmed for the prose authority** | The case request explicitly states that Oct 5 shared cap $110 replaces the Oct 29-era $133. Direct scope data contains `scope_1381` and `scope_1382`, and exact ad-limit records give placement-specific ceilings of $72 and $53 effective Oct 5. The `$110` and `$133` values are not stored as separate structured limit rows, so the shared-cap amount must be parsed from the request text and applied across both placements. |
| Cases 642 and 643 use 98 adjudicated checkouts and two unresolved checkouts to produce 0--2% and 1--3% worst-case ranges. | **Confirmed** | The request text supplies these inputs. Arithmetic gives case 642 a best/worst range of 0--2%, so it passes; case 643 gives 1--3%, so it fails the 2% ceiling. The request, not a missing report, is the authority for the unresolved counts. |
| Sample case 01 uses Boston `$55` text spend, Seattle `$110` video spend, and `$15` unallocated. | **Confirmed** | The allocations are 55 for `ad_12`/`scope_110` and 110 for `ad_13`/`scope_29`; 180 - 165 = 15. `delivery_03` is 15 outcomes from $90 = $6/outcome, and secondary report 03 is 1/30 = 3.33%. |
| Sample case 01 Boston secondary rates are 3/25 and 1/25 for video and text. | **Confirmed** | Outcome 12 and outcome 8 show $72/12 = $6 and $72/8 = $9 for the two Boston arms. Secondary reports 01 and 02 give 3/25 and 1/25, or 12% and 4%. |
| Sample case 01 should not use the pending Seattle text report for today's decision. | **Confirmed** | Secondary report 04 is pending and secondary report 05 has a later Jun 8 result; the case cutoff is Jun 5. The pending row cannot establish a pass. |
| Case 01's 00:03--00:04 creative finding is supported by `video-segment_02`. | **Confirmed as a timestamp/segment reference** | The segment row is for `delivery_03`, starts at 3000 ms, ends at 4000 ms, and contains the cited 36 CTA clicks. The SQL data establishes the segment; visual confirmation of the exact phone shot is not independently encoded in these tables and remains an asset-inspection result. |
| The 37 worked plans contain 59 funded ad/scope pairs and two plans with no spend. | **Confirmed** | Direct parsing of `sample_output.csv` gives 37 output rows, 59 allocation objects, and 2 rows with empty `allocations_json`. |
| Worked sample budgets reconcile. | **Confirmed** | Directly parsing the sample budgets and allocation objects is consistent with one allocation row per sample request and the stated budget less allocations. |
| The family definitions and reconciliation rules fully describe all edge cases. | **Unchecked / incomplete** | The family CSV and findings are useful navigation aids, but no audit has tested every one of the 500 requests against the stated rules. Unknown replacement notes, fixed packages, coupled caps and prose-only exceptions remain untested. |
| Every creative claim in the worked plans is visually correct. | **Unchecked** | Only record relationships and the sample text/timestamp references were checked; media content was not exhaustively inspected. |
| Every one of the 500 scored decisions is already supported by a verified plan. | **Unchecked** | No full scored run or independent 500-case evaluator pass was performed. |
| The 500 case IDs need not be consecutive. | **Confirmed** | The CSV contains 500 distinct IDs; generation must key on `case_id`, not row-index assumptions or numeric sequencing. |
| All 59 worked allocation pairs match eligible campaign deliveries and outcome/secondary evidence. | **Confirmed in the sample baseline** | The sample review described in FINDINGS links the 59 pairs to campaign deliveries and relevant reports. It should not be treated as independent recalculation of all metrics or recommendations. |

### Requirements not covered or undercovered

1. **Executable API contract.** The problem statement requires a recommendation API but does not specify transport, request signature, service startup command, or return behavior in code.
2. **Runtime and dependencies.** SOLUTION_DESIGN.md proposes Python and tools, but no minimum Python version, package manifest, model provider/API, or local executable transport is selected.
3. **Exact evaluator packaging and verdict schema.** The requirement says to give one reasoned verdict per scored `case_id`, but it does not prescribe a Markdown format or required fields beyond the evidence/reasoning/decision categories.
4. **Scored trace format and retention.** `code.zip` must include scored agent traces, but no required filename, schema, trace granularity, or redaction format is specified beyond the general coding-agent trace instructions.
5. **Full usage accounting.** The system must report provider/model, calls, input/output tokens, total tokens, averages and cost, but it does not define the price source, retry/accounting policy or precision for estimated costs.
6. **Artifact packaging.** The submission guide requires a clean staged `code.zip`, root `output.csv`, and root `chat_transcript.zip` containing `log.txt` plus `agent-trace.zip`. The design covers solution reports but needs an explicit packaging/check command and clean-directory rules.
7. **CSV encoding and line endings.** The output guide requires UTF-8, LF, exact header, one row per scored case, compact single-line JSON, numeric zero and JSON null. The design validates fields but should explicitly state the serialization and newline implementation.
8. **No manual output editing.** The design and findings both say to regenerate after defects, but they do not define an automatic post-run check that fails if `output.csv` cannot be reproduced directly from the API.
9. **Independent evaluator threshold.** The contract says to review evidence, reasoning and decisions, but it does not provide an external pass/fail threshold or penalize missing fields versus incorrect decisions in detail.
10. **Trace export for this VS Code/Copilot SDK session.** `agent_trace_instructions.md` provides generic hosted-tool guidance, but no exact Copilot SDK export command or session-path location is established in the documents.

### Ambiguities and questions for the organizers

- **API contract:** What exact entry point, environment variables, request/response shape, and timeout should a submitted solution expose for `marketing_requests.csv`?
- **Output rerun source:** Should the root `output.csv` be generated from `marketing_requests.csv` directly or from a challenge-supplied API invocation, and which command is authoritative?
- **Missing or zero secondary denominator:** Should a missing report, numerator/denominator mismatch or denominator zero always return `unavailable` and block funding, or are there case-specific exceptions?
- **Superseded snapshots:** What is the authoritative precedence when replacement language conflicts with an older report but no explicit case instruction names the governing report?
- **Partial or pending evidence:** May a case allocate less than the full budget to a confirmed option while withholding capacity, or must all eligible capacity be consumed when the objective permits?
- **Shared caps and overlapping packages:** When a case mentions both scope caps and a separate shared cap, should the shared cap be applied to gross allocations or only to the remaining allocation after account-specific limits?
- **Net value and incentive timing:** For `net_value`, should incentives be deducted once, by reservation, by qualifying order or only when the request prose explicitly says so? The documents should name the rounding and scaling convention.
- **Forecast rounding:** For fixed blocks and historical outcome scaling, should floor/round operations be applied per block, per ad/scope or after combining complete plans?
- **Cost pooling:** For multiple deliveries of one ad/scope, should spend and qualifying outcomes always be pooled, or should recency, date, experimental assignment and settled windows be used to choose a subset?
- **Peer and historical benchmarks:** When a peer is numerically comparable but creative language or audience differs slightly, what minimum evidence is needed before it changes funding versus merely inspiring a test?
- **Creative approval and media:** Does a single timestamp/frame establish approval, or must the agent confirm the complete served window and inspect the paired arm/master?
- **A/B credit:** How should a model score a completed comparison that changes both creative and delivery conditions, and what field is required to show that credit was withheld?
- **Model availability and reproducibility:** Which model/provider may be used at evaluation time, and how strict is reproducibility when model output is nondeterministic? Should prompts be in `code.zip` and no external state be used?
- **Cost report assumptions:** Which list price or observed run rate should estimate cost, and must retries, generation calls and evaluator calls be separated and included?
- **Scoring of free text:** Are rationales and creative ideas manually/judge-graded, evaluator-checked, or compared to hidden answer patterns, and how much value does the JSON evidence have relative to English text?

### Deterministic code versus LLM work

**Deterministic code**

- Parse `marketing_requests.csv`, campaign briefs and the required output header.
- Apply `as_of`, reporting, delivery and settlement-date filters.
- Join records only through `campaign_id`, `case_id`, `scope_id`, `ad_id`, `delivery_id`, `comparison_id` and `arm_id`.
- Reconcile outcome and secondary rows separately per delivery.
- Compute cost per outcome, numerator/denominator rates, net contribution and projected whole counts.
- Enforce operators, pending/unavailable states, confirmed-zero behavior and floor/ceiling limits.
- Apply scope/ad/shared caps, fixed-block rules, exclusions and budget reconciliation.
- Enumerate small coupled-feasible plans and apply stable tie-break rules.
- Serialize compact, single-line JSON arrays, validate IDs and emit one UTF-8/LF CSV record per case.
- Recompute and independently verify every metric and allocation in the evaluator.

**LLM-assisted work**

- Extract requirements and hidden conditions from free-text questions and report notes.
- Resolve natural-language success-event, population and measurement-definition matches.
- Decide whether a dated replacement or correction supersedes a snapshot.
- Interpret signed terms, creative approval conditions and case-specific exceptions.
- Inspect and cite image/video details, copy, CTA and timestamp evidence.
- Decide whether completed A/B arms isolate a change or compare only full creative versions.
- Judge historical/peer comparability across goal, audience and measurement window.
- Propose a follow-up creative/test and set the primary/secondary switching rule.
- Write concise rationale text tied to approved facts and unresolved caveats.
- Classify material ambiguity and decide whether to request a focused follow-up or withhold spend.

### Proposed milestone order

1. **Contract and data baseline** — Implement CSV/SQLite readers, exact header and JSON schemas, plus cutoff/status helpers. This must come first because every later result depends on stable identifiers and serialization.
2. **Deterministic evidence retrieval** — Build scoped case inventory, report lookup, settlement filtering and source-ID trace records before allocation logic.
3. **Measurement reconciler** — Recompute primary and secondary values, handle replacements, pooling and pending/missing/zero states, then test against `case_01`, 247, 82, 642 and 643.
4. **Request-obligation extraction** — Add LLM interpretation for prose-only rules, success definitions, creative terms, fixed packages and test requirements after deterministic facts are reliable.
5. **Creative and comparison review** — Add catalog/media inspection and A/B arm reconstruction. Defer broad media understanding until the core evidence pipeline is stable.
6. **Allocation engine** — Implement objective-specific ranking first, then small exhaustive planners for fixed/coupled decisions. Add stable tie-break and budget/cap reconciliation.
7. **Plan writer and independent evaluator** — Separate fact serialization from narrative generation; run deterministic verification after the LLM writes rationale and recommendations.
8. **Sample/full-run validation** — Validate all 37 worked cases, the exact case-ID set, 500 JSON rows and evidence reconstruction, then fix source code and rerun rather than post-processing CSV.
9. **Packaging and trace reporting** — Create clean `code.zip`, usage and evaluation reports, coding traces and final chat archive; verify extraction, run command and archive contents.
