# Implementation Audit Findings

**Audit date:** 2026-12-13

## Scope

This review audited the implementation against `problem_statement.md`, `AGENTS.md`, `SUBMISSION.md`, `agent_trace_instructions.md`, the generated `output.csv`, the independent evaluator, traces, usage reporting, and existing packaging artifacts.

## Secondary review - 2026-12-13

**Do not rely on the 473 PASS verdicts for submission readiness.** Running `evaluate_case_deterministic` again with the scored traces reproduced 473 PASS, 27 NEEDS_REVIEW and zero FAIL. Independent checks below found incorrect spending among the passes. This review checked all rows structurally and selected request families in depth. It did not independently adjudicate every creative or allocation.

## Additional findings

### High: Six of ten single-booking answers fail the client's decision rule

Filter `marketing_requests.csv` for "Round the projected count down". Join signed quotes to deliveries by scope and ad, then to settled reports by delivery ID through each cutoff. Both options in each row below clear the 10% secondary ceiling and fit individually. Compute floor(quote x qualifying outcomes / historical spend) before choosing one. All six received PASS. Source columns give numeric suffixes in option order.

| Case | Signed options and projected counts | Submitted USD | Correct booking and remainder | ad-limit / delivery / outcome-report / secondary-report |
|---|---|---|---|---|
| case_54 | ad_41 $150 = 11, ad_42 $71 = 7 | ad_42 $71 | ad_41 $150, leave $10 | 713,715 / 825,826 / 1654,1653 / 894,895 |
| case_63 | ad_28 $131 = 15, ad_29 $62 = 9 | ad_29 $62 | ad_28 $131, leave $14 | 707,709 / 837,838 / 1682,1681 / 906,907 |
| case_247 | ad_131 $53 = 12, ad_132 $107 = 17 | ad_131 $53 | ad_132 $107, leave $13 | 731,733 / 1000,1001 / 2056,2058 / 1069,1070 |
| case_307 | ad_41 $75 = 13, ad_42 $151 = 18 | $75 + $85 | ad_42 $151, leave $9 | 716,718 / 1045,1046 / 2161,2163 / 1114,1115 |
| case_308 | ad_131 $112 = 12, ad_132 $55 = 8 | ad_132 $55 | ad_131 $112, leave $8 | 734,736 / 1048,1049 / 2171,2170 / 1117,1118 |
| case_440 | ad_28 $65 = 12, ad_29 $138 = 19 | $65 + $80 | ad_29 $138, leave $7 | 710,712 / 1160,1161 / 2424,2426 / 1229,1230 |

`code/allocation/engine.py:22-51,212-276` ranks historical counts on the ordinary path. The single-block flag stops further spending but cannot correct the ranking. Cases 307 and 440 have empty constraints and receive partial second blocks. The package solver accepts supplied projections. In case_63 the trace assigns ad_29 20 outcomes despite floor(62 x 64 / 414.16) = 9. The rationale recommends ad_28 while the CSV funds ad_29. `code/agent.py:351-354` accepts replacement prose without reconciling it to the locked decision.

Derive indivisible options and projections from signed records, enforce mutual exclusion and generate the explanation from the selected option. Regression-test all ten, including the four matching choices (197, 477, 520, 586).

### High: Case_71 applies a superseded creative requirement

The $150 rollout funds ad_201 using a side profile at 33.011-34.610 seconds (`video-segment_559`). That matches preliminary limits 815/817. Signed `ad-limit_819` and `ad-limit_820` require forward-facing outdoor running with a training caption and explicitly reject a fit-only side profile. The trace asks about the old cue, and the rationale cites the signed IDs for the opposite requirement. The evaluator passes it. The cited observation does not establish eligibility. Reinspect the delivered windows against the signed cue before funding either variant. Resolve the governing text before forming inspection questions and verify the supporting observation against that text.

### High: Thirteen explicit follow-up requests lack a proposed comparison

Of 30 questions containing "Propose one follow-up", 13 have only an analyzed entry in `comparisons_json`. These are cases 71, 86, 93, 127, 228, 305, 376, 409, 435, 455, 456, 579 and 612. Only 305 received NEEDS_REVIEW, for a source warning. In case_71 a framing idea and a $160 estimate appear elsewhere, but the proposed arms, controls and two-metric decision rule are missing from the comparison. Require a separate future design even when immediate test funding is unavailable. Verify both arm costs, fees and reporting time against the request where specified.

### High: The deterministic evaluator accepts unsupported decisions and missing reasoning

In-memory negative tests against `code/evaluation/checks.py:108-335` kept the original traces. Each baseline and each independently modified row returned PASS. No CSV was edited.

| Case | Single test scenario | Missing validation |
|---|---|---|
| case_36 | Replace the funded ad ID with `ad_missing` | Unknown ads and absent candidate pairs bypass conditional checks. Require a campaign ad and eligible matching pair. |
| case_63 | Reduce $62 to $61 and increase the remainder by $1 | Check exact signed amounts and conflicts. Fixed packages skip the ordinary secondary and ad-cap checks without an aggregate replacement. |
| case_71 | Set metrics, creative recommendations and comparisons to empty arrays | Require funded-pair metrics and request-specific content. Verify both completed arms and the creative evidence. |
| case_50 | Supply only a proposed status in the comparison | Pricing checks run only when both money fields exist. Require a complete design and independently recompute feasibility. |

Also aggregate duplicate ad/scope spending before checking ad caps. Verify actual retrieval and claim support from tool results. A trace file's presence and valid source IDs alone cannot establish either.

## Reassessment of the seven original findings

### Low: Ad-limit date ambiguity and fallback risk, no observed cutoff leak

The original high-severity claim overstated the evidence. `code/evidence/store.py:230-253` filters reported dates through `as_of`. `code/measurement/reconciler.py:252-274,467` uses the decision deadline for effectiveness. Of 666 scored limit rows known by cutoff, 68 become effective later, all after the deadline and all with an earlier applicable row for the same pair. Switching the date alone changes no governing limit here. For example, case_62 retains the zero cap in ad-limit_138 despite the later release in ad-limit_139.

The real edge case is `pool = applicable if applicable else limits`, which selects a future row when none applies. Return an explicit no-active-limit result instead. Test future-only and intervening releases separately, using the request's operating window for applicability and the cutoff for publication.

### High: The evaluator inherits prose constraints from the agent trace

`code/evaluation/checks.py` loads `applied_constraints` from the per-case agent trace and uses those constraints for its decision and skips ordinary ad-cap and secondary checks when fixed packages are present. The scored traces contain 75 cases with shared caps and 10 with fixed packages.

This means the evaluator does not independently reconstruct:

- Shared spend caps
- Signed per-ad contribution overrides
- Bounded audits
- Additional safety checks
- Fixed packages
- Excluded placements
- Single-block constraints

This weakens the claim that the evaluator independently reviews Evidence, Reasoning, and Decision.

**Required correction:**

- Parse and validate prose constraints directly from the campaign brief/request as part of an independent evaluator pass.
- Compare the evaluator-derived constraints with the agent's `applied_constraints`.
- Flag missing, extra, or incorrectly interpreted constraints.
- Do not rely on the agent trace as the source of truth for constraints.

### High: The evaluator does not prove objective optimality

The deterministic evaluator performs partial checks covering

- Budget reconciliation
- Scope and ad eligibility
- Scope and ad caps
- Shared caps
- Secondary-metric compliance
- JSON structure
- Basic metric agreement

It does not independently prove that the allocation maximizes or satisfies the request's stated objective:

- `cost_per_outcome`
- `net_value`
- `max_confirmed_outcomes`

It also does not independently enumerate or verify all fixed-package combinations.

The objective gap is confirmed by the six decisions above. The contract requires checking the client objective. A formal optimality proof for every request is an optional implementation strategy.

**Recommended correction**

- Independently solve or reconstruct the objective after verifying independently derived constraints.
- Compare every emitted allocation against the independently derived optimum or feasibility result.
- Add explicit objective mismatch failures rather than only PASS/NEEDS_REVIEW warnings.
- Expand fixed-package evaluation to verify conflict, eligibility, budget, cap, and secondary-limit combinations.

### Medium: 26 source-ID warnings and one creative-ID warning

The current `code/evaluation/evaluation.md` reports 473 PASS and 27 NEEDS_REVIEW cases.

Only 26 verdicts flag source IDs. Case_317 instead uses the literal string `"null"` as a creative ad ID. Use a real ID or JSON null where appropriate. Some source warnings reflect combined IDs such as `ad-limit_280, ad-limit_281`. Cite each separately. Examples include unverified `source_id` values such as:

- `RECONCILED_CANDIDATES`
- `compute_allocation_plan`
- `inspect_creative(ad_63)`
- `ad_limits`
- `ad_128_limits`

Internal tool names are not valid source identifiers for reports, comparisons, deliveries, scopes, ads, limits, or creatives.

**Required correction:**

- Remove internal tool-name references from `evidence_refs_json`.
- Replace them with valid dataset IDs.
- Tighten source-ID validation so internal labels become failures or evidence warnings rather than merely NEEDS_REVIEW items.
- Do not cite a tool call as evidence where the underlying record ID or creative detail is available.

### Medium: Resume mode can reuse stale or mismatched plans

`code/main.py` reloads a trace by case ID when `--resume` is enabled. `code/traces.py` validates only that the trace JSON can be parsed and that it contains a valid `PlanResult`.

It does not verify that the trace matches the current:

- Marketing request
- `as_of`
- Budget
- Campaign
- Dataset version
- Applied constraints
- Output generation configuration

**Required correction:**

- Add a trace fingerprint or full request/config comparison.
- Recompute and validate the plan when any relevant input differs.
- Include the dataset or source snapshot identity in the trace.
- Optionally validate traces against the independent evaluator before reuse.

### Low: The reproduction command omits mixed-model routing

The report meets the published usage-field requirements and explicitly lists assumed rates and estimated costs. The 1,155 usage entries across 500 IDs sum to 5,360,184 tokens. The log already records model and stage, with 660 calls on Gemini 3.5 Flash Lite and 495 on 3.1 Flash Lite. The command names only 3.5. Cases 175 and 537 each have two first-turn entries on different models. Their presence alone does not prove double billing.

Document model switches and which attempts contributed to the final plans. Record nondefault flags if used. Resume, explicit default flags and provider invoices are not contract requirements.

### Medium: Chat transcript artifacts are missing

The required chat transcript artifacts are not present:

- `chat_transcript.zip`
- `agent-trace.zip`

This gap must be addressed before submission. `log.txt` is present and was updated during this audit.

**Required correction:**

- Complete any available coding-agent session exports.
- Create `agent-trace/` and an `agent-trace.zip`.
- Create `chat_transcript.zip` with `log.txt` and `agent-trace.zip` at the archive root.
- Inspect both archives for credentials and unrelated session history.

## Confirmed working on secondary review

- `output.csv` contains exactly 500 unique scored case IDs.
- The CSV header matches the required contract exactly.
- All 500 JSON-bearing rows parse as arrays of objects.
- These checks establish outer shape only.
- The independent script found 570 allocation records and zero budget reconciliation mismatches.
- The existing `code.zip` passes ZIP integrity testing.
- The existing `code.zip` contains 500 per-case scored traces.
- The existing `code.zip` includes `evaluation/evaluation.md` and `evaluation/usage_report.md`.
- The existing `code.zip` contains no supplied dataset files, nested ZIP archives, virtual environments, caches, Git metadata, or obvious credential filenames. This was a file inventory check, not a full secret scan.

## Packaging Status

No packaging or archive operation was performed by this audit. The existing `code.zip` was inspected only. `chat_transcript.zip` and `agent-trace.zip` remain to be prepared.
