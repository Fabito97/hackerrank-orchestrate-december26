# Audit Verification & Fix Plan

**Date:** 2026-12-13  
**Basis:** Empirical verification of all 11 findings in [AUDIT_FINDINGS.md](AUDIT_FINDINGS.md) against `dataset/`, `output.csv`, `code/traces/scored_run/`, and `code/` (zero code modified).

---

## Secondary review verdict - 2026-12-13

**Approve with revisions.** The original plan covered all 11 findings. Two remedies were sound, seven needed stronger checks and two were insufficient. The steps below incorporate the recommendations. Implementation and verification remain pending.

| Finding | Original remedy | Reason and recommendation |
|---|---|---|
| 1. Single bookings | Sound | Signed prices and floored projections directly implement the client's rule. Test all ten choices and their explanations. |
| 2. Creative eligibility | Partial | Showing the current cue still permits an unsupported purchase. Require evidence of compliance before funding. |
| 3. Follow-up tests | Partial | A retry can fail. Validate the corrected design and flag any remaining omission. |
| 4. Evaluator coverage | Partial | Schema checks miss unsupported claims. Check retrieval, both arms, metrics and rationale against records. |
| 5. Future limits | Partial | A missing cap can allow unrestricted spending. Distinguish a future-only approval from an unrestricted placement. |
| 6. Constraints | Partial | Reconstruct all applicable rules from the brief, request and records, including exclusions and safety checks. |
| 7. Objectives | Insufficient | Reusing the production solver repeats its errors. Verify feasibility and objective value separately and allow valid ties. |
| 8. Citations | Partial | Prefixes can match invented IDs. Verify each record, its cutoff and its relevance to the claim. |
| 9. Resume | Partial | Legacy traces lack fingerprints. Include data, prompts and configuration in the identity and start a fresh run. |
| 10. Usage | Insufficient | The append-only ledger can mix executions. Isolate the final run and reconcile every included call. |
| 11. Packaging | Sound | The archive layout matches the submission instructions. Inspect both archives before upload. |

**Priority recommendation.** Establish regression tests first. Complete independent verification and isolate execution records before spending on a fresh 500-case run. Package only after resolving confirmed violations.

## 1. Empirical Verdict Summary

The table records evidence for all 11 findings. Findings 5 and 9 describe implementation risks. Neither establishes a scored failure. The verdicts above assess the proposed remedies separately.

| # | Severity | Finding | Status | Empirical Proof | Root-Cause Fix |
|---|---|---|---|---|---|
| 1 | High | 6 of 10 single-booking ("Round the projected count down") answers fail the client's decision rule (`case_54, 63, 247, 307, 308, 440`) | **CONFIRMED** | Direct SQLite calculation `floor(quote * outcomes / spend)` confirms all 6 wrong bookings (`case_54`: `ad_41 $150=11` vs submitted `ad_42 $71`; `case_63`: `ad_28 $131=15` vs submitted `ad_29 $62`; `case_247`: `ad_132 $107=17` vs `ad_131 $53`; `case_307`: `ad_42 $151=18` vs `$75+$85`; `case_308`: `ad_131 $112=12` vs `ad_132 $55`; `case_440`: `ad_29 $138=19` vs `$65+$80`). | Deterministically derive indivisible single-quote options & `floor(quote * outcomes / spend)` from SQLite settled records, enforce mutual exclusion, and generate rationale from the locked winner. |
| 2 | High | `case_71` applies superseded preliminary creative requirement | **CONFIRMED** | `ad-limit_815/817` (`2026-07-13`, side-on view) were superseded by `ad-limit_819/820` (`2026-07-15`, forward-facing outdoor running with training caption, rejecting fit-only side profile). Trace `case_71.json` confirms `inspect_creative` queried the superseded side-on cue and funded `ad_201` ($150). | Resolve the governing cue, inspect the delivered window and enforce eligibility before funding. |
| 3 | High | 13 explicit `"Propose one follow-up"` requests lack a `proposed` comparison | **CONFIRMED** | Of 30 requests containing `"Propose one follow-up"`, exactly 13 lack `status == "proposed"` in `comparisons_json`: `case_71, 86, 93, 127, 228, 305, 376, 409, 435, 455, 456, 579, 612`. | Require a complete proposed design, retry once and reject unresolved omissions. |
| 4 | High | Deterministic evaluator accepts unsupported decisions & missing reasoning | **CONFIRMED** | All 4 negative tests against `evaluate_case_deterministic()` returned `PASS []`: `case_36` (`ad_missing`), `case_63` (`$62 -> $61`, `unalloc +1`), `case_71` (empty `decision_metrics_json`, `creative_recommendations_json`, `comparisons_json`), `case_50` (`[{"status": "proposed"}]` stub). | Require funded `(ad_id, scope_id)` to exist in `evidence.ads` (`campaign`) and `cand_map`, aggregate duplicate pair spend before cap checks, require non-empty metrics for all funded pairs, validate complete `proposed` comparison fields + recomputed pricing, and require follow-up proposals when requested. |
| 5 | Low | Ad-limit future-only fallback risk (`pool = applicable if applicable else limits`) | **CONFIRMED** | `code/measurement/reconciler.py:258` falls back to future-effective rows when `applicable` is empty (no scored case currently triggers it). | Represent future-only limits explicitly and test applicability against the operating window. |
| 6 | High | Evaluator inherits `applied_constraints` from agent trace | **CONFIRMED** | `code/evaluation/checks.py:124-130` loads `trace["applied_constraints"]` and skips ordinary ad-cap/secondary checks when `fixed_packages` is non-empty. | Build an independent deterministic prose-constraint parser in `code/evaluation/` (quotes/floor projections, shared caps `<= as_of`, bounded audits, signed per-ad contributions, follow-up obligations) and fail on missing/mismatched constraints. |
| 7 | High | Evaluator does not prove objective optimality | **CONFIRMED** | `evaluate_case_deterministic()` checks some feasibility conditions and never independently solves `cost_per_outcome`, `net_value`, `max_confirmed_outcomes`, or fixed-package enumeration against emitted allocations. | Use a separate evaluator solver and compare feasible objective values, allowing ties. |
| 8 | Medium | 26 source-ID warnings + 1 creative-ID warning (`case_317` `"null"`) | **CONFIRMED** | `code/evaluation/evaluation.md` shows 26 `NEEDS_REVIEW` cases citing internal tool names (`RECONCILED_CANDIDATES`, `compute_allocation_plan`, `ad_limits`) or comma-joined IDs (`ad-limit_280, ad-limit_281`) and `case_317` using literal `"null"`. | Normalize IDs, verify record-level support and regenerate affected plans during the full run. |
| 9 | Medium | `--resume` mode can reuse stale/mismatched traces | **CONFIRMED** | `code/traces.py:60-72` validates only `PlanResult` schema with no request/cutoff/budget/config fingerprint. | Fingerprint all inputs listed in Step 1 and reject legacy or mismatched traces. |
| 10 | Low | `usage_report.md` reproduction command omits mixed-model routing | **CONFIRMED** | `usage.jsonl` has 660 calls on `gemini-3.5-flash-lite` + 495 on `gemini-3.1-flash-lite` (with multiple first-turn entries on `case_175` and `case_537`), while the reproduce command names only `gemini-3.5-flash-lite`. | Isolate calls by execution and report the final run with its actual routing and flags. |
| 11 | Medium | `chat_transcript.zip` and `agent-trace.zip` are missing | **CONFIRMED** | Neither file exists at the repository root yet (`log.txt` is present and up to date). | Export coding-agent traces to `agent-trace.zip` per `agent_trace_instructions.md` and package `chat_transcript.zip` with `log.txt` and `agent-trace.zip` at the root. |

---

## 2. Prioritized Fix Plan

### Step 0 - Establish the baseline

Preserve the existing output, traces and usage ledger. Reproduce the four negative tests in memory and record the original 473 PASS and 27 NEEDS_REVIEW verdicts. Use worked samples for positive controls and the six incorrect bookings as regression cases.

### Step 1 - Correct generation and evidence handling

1. In `measurement/reconciler.py` and `tools.py`, filter publication by `as_of` and resolve effectiveness against the requested operating window. Separate governing, superseded and future rows. If approval is required and none is active, withhold spend. Test future-only limits and releases between cutoff and deadline.
2. For mandatory creative requirements, record eligible, ineligible or insufficient evidence with the governing ID and exact media window, image detail or copy. Fund only confirmed eligible placements. Reinspect case_71 and similar cases.
3. In `allocation/engine.py`, enforce at most one full signed booking when requested. Compute `floor(quote * settled qualifying outcomes / same-delivery spend)` for each eligible option with positive spend. Check the settled secondary rate and caps. Generate the rationale from the selected booking and remainder.
4. In `agent.py`, require explicit follow-ups even when unaffordable. Check both arms, a single intended change, fixed controls, the two-metric decision rule and applicable price and timing fields. Allow one targeted retry, validate again and flag unresolved failures before accepting the plan.
5. Split joined references, normalize literal null IDs and replace tool labels with supporting dataset IDs. Verify existence, scope, publication and claim support.
6. In `traces.py` and `main.py`, fingerprint the full request, brief, dataset and media snapshot, prompts, model settings, constraint rules and implementation version. Reject missing or mismatched fingerprints. Test each input change and a valid cache hit.

### Step 2 - Verify independently

1. Reconstruct constraints from the request, brief and SQLite records. Include signed contributions, bounded audits, extra safety checks, shared caps, exclusions, single blocks, fixed packages and test obligations. Compare with the trace and flag discrepancies. Check actual retrieval against the records needed for the decision.
2. Implement a separate verifier under `code/evaluation/`. Do not call `build_plan()` as the reference solver. Recompute outcomes, costs and net value from source records. Enumerate feasible package combinations and check signed amounts, conflicts and the applicable per-placement or pooled secondary limit. Compare objective values for optimization requests, accepting feasible ties unless a tie-break is specified.
3. Require eligible campaign pairs, aggregate duplicate spend before cap checks and verify metrics for each funded pair. Check completed arms, creative observations and rationale against the evidence and allocation. Recompute test costs from both arms and fees, compare with rollout remainder and include delivery and reporting time.
4. Require all four original mutations to FAIL for the intended reasons. Also test suboptimal choices, conflicting packages, duplicate overspend, wrong contributions, stale cues, invented citations, missing secondary checks, incorrect test costs and dates, and contradictory explanations. Verify that valid controls and equivalent optima pass. Check all ten single-booking cases against independently calculated winners and remainders and all 30 explicit follow-up requests for complete designs.

### Step 3 - Generate and evaluate a fresh 500-case run

1. None of the 500 existing scored traces has the new fingerprint. Preserve them as baseline evidence. Use a new run ID, trace directory and usage ledger. Start without `--resume`. Reserve resume for matching checkpoints from the same execution.
2. Generate root `output.csv` through the solution API using `code/main.py`. Evaluate all 500 cases. Fix confirmed defects in code and regenerate through the API. Keep superseded runs separate.
3. In `evaluation/main.py`, select usage by run ID and reconcile calls by case, attempt, model and stage. Include attributable retries and correction turns, distinguish evaluation usage and exclude historical runs. Document actual flags, model switches, token totals, pricing assumptions and cost averages.
4. Check exact header and case coverage, JSON arrays, budget reconciliation, one verdict and trace per scored case, and the final usage report. Investigate remaining warnings and resolve confirmed violations before packaging.

### Step 4 — Re-package & Finalize Submission
1. Rebuild fresh `code.zip` with updated code, 500 scored traces, `evaluation/evaluation.md`, and `evaluation/usage_report.md`, and verify archive integrity and zero secrets.
2. Export `agent-trace.zip` and package `chat_transcript.zip` (`log.txt` + `agent-trace.zip`).
