# Implementation Audit Findings

## Confirmation of 1b6197f - 2026-12-14

**The reviewed allocation and pricing fixes pass.** Both AT&T proposals now vary initial screening messages and preserve four active lines. The $64 test exceeds the $44 balance in case_233 and fits the $71 balance in case_352. For precision, case_352 should also explicitly mention completed transfers within seven days in the fixed qualifying event.

All nine regression tests and 500 saved-row evaluations passed. The 14 creative reversals and 14 comparison omissions all failed as intended. All 571 allocations reconcile. The code archive matches the checkout, including all 500 trace plans and both reports. Usage reconciles to 1,236 calls, 5,924,065 tokens and $0.5962 under the existing attribution convention. All ZIPs passed integrity checks. The transcript matched the pre-review log.

The cost validator rejects “$999.99 per outcome” but still accepts the original “cost per outcome of $999.99” probe in case_126. This is an evaluator coverage gap demonstrated in memory, not a claim in the saved output. Root starter-document links now resolve. Relative links to root files still need a parent-directory prefix in docs/FINDINGS.md and docs/SOLUTION_DESIGN.md.

## Recheck of e562518 - 2026-12-14

**The four pricing discrepancies are resolved.** This review supersedes the prior pricing hold. The saved rationales and structured estimates agree for cases 91 ($48 against $27), 122 ($54 against $37), 233 ($64 against $44) and 352 ($64 against $71). The rollout amounts and budget checks pass.

All nine offline tests and all 500 deterministic evaluations passed. All 14 creative reversals and all 14 proposed-comparison removals failed as expected. The 999-outcome mutation in case_126 now fails. The 500 unique CSV rows match their trace plans and all 571 allocations reconcile. The usage ledger matches 1,237 calls, 5,928,583 tokens and $0.5966 under the saved run-tag convention. The ZIP files passed integrity checks and the packaged code, scored traces and reports match the checkout. No model calls were made.

### Remaining review points

- **Case_233 needs a clearer test design.** Its arms change the required active line count to two versus three while the fixed success event requires four active lines with completed ports. Case_352 should clarify that relaxed eligibility applies only to initial screening. For both, compare the existing message with an earlier four-line eligibility question. Keep the qualifying event, audience, placement, offer and seven-day window identical. Use confirmed cost per qualifying household and the 10% transfer-failure ceiling to decide. Preserve the verified costs and rollout.
- **Evaluator limitation.** A local case_126 mutation claiming $999.99 per outcome for both arms still passed. The saved row did not contain this error. Check arm-level cost claims against settled spend and outcomes in addition to count validation.
- **Documentation and packaging.** The move left broken relative links in AGENTS.md and several documents, including the dataset links in docs/problem_statement.md. The outer transcript matched the pre-review log at inspection time. Refresh it after the last development entry and finished session export.

## Final recheck of 0a62039 - 2026-12-13

**Verdict: previously flagged allocations corrected. Four pricing explanations still need reconciliation before sign-off.** This review supersedes earlier results. No model calls were made.

All nine regression tests passed. The evaluator returned 500 PASS. Each of the 14 earlier creative allocation reversals failed, as did removing comparisons from each of the 14 requests using “of media per arm”. Case_305 now funds ad_213 for $120. Case_233 funds both markets and leaves $44. Case_374 includes the $56 comparison. Case_113 no longer adds the unsupported setup fee.

| Case | Saved explanation | Verified test cost and balance |
|---|---|---|
| case_91 | Both rationale and comparison finding claim $12 per arm and sufficient funds. | Two $24 arms cost $48. The $27 balance falls $21 short. |
| case_122 | The rationale proposes $18.50 per arm. | Two $27 arms cost $54. The $37 balance falls $17 short. |
| case_233 | The rationale claims $16 per arm meets a $32 per-arm minimum. | Two $32 arms cost $64. The $44 balance falls $20 short. Keep the four-line success event fixed when testing earlier qualification. |
| case_352 | The rationale proposes $70 while the structured estimate is $64. | Both fit $71. Identify the $64 minimum and use one consistent proposed price. |

In `code/agent.py:484-523`, pricing reconciliation updates the structured fields after accepting the model's prose. Generate the pricing sentences in both rationale and finding from the same final amounts. Regenerate the affected plans through the API and rerun the local checks. No full model rerun is needed for these findings.

The evaluator still accepts a fabricated 999-outcome claim with valid arm IDs in case_126. This was an in-memory probe only. The four-digit threshold in `code/evaluation/checks.py:429-437` misses smaller errors. Compare explicit outcome claims with the corresponding settled counts.

The CSV header and 500 unique IDs match. All 571 allocations reconcile to their budgets, and all serialized plans match the CSV. The usage ledger reconciles to 1,237 attributed calls, 5,926,924 tokens and $0.5964 under the saved run-tag convention. All three local ZIPs passed integrity checks. The code archive matched local contents and the outer transcript contained the expected two files at inspection time. Refresh the transcript after the final log entry and session export.

## Working tree recheck after 951d3ec - 2026-12-13

**Verdict: the 14 previous allocation issues are corrected. Hold submission for the remaining issues below.** This section supersedes the earlier review. All eight local regression tests passed. The deterministic evaluator returned 500 PASS. I reversed each of the 14 changes individually in memory and all 14 failed. No model calls were made.

### High priority saved-plan issues

| Case | Evidence and impact | Recommended correction |
|---|---|---|
| case_233 | The trace turns ad-limit_31 ($96 for ad_28 in scope_301 only) into a shared cap over two markets. The CSV funds only Dallas and leaves $119. The rationale claims another $75 in Houston and $44 left. Houston scope_302 is eligible and ad_29 passes at 7.84% against 10%. | Restrict the cap to its signed pair. Fund $96 and $75, leaving $44. The $64 minimum test cannot fit. Verify shared caps independently of the trace. |
| case_91 | The request requires at least $24 of media per arm. The proposal prices two arms at $24 total and reports that $27 is enough. | Use a minimum of $48. The shortfall is $21. |
| case_374 | The request explicitly asks for a comparison. The output contains none. | Include the design and switching rule. Two $20 arms plus $16 setup require $56, exceeding the $37 balance by $19. |
| case_305 | The inspector found the safety headline in ad_213 but rejected it because the model-check caption was absent from the image. The catalog supplies that caption separately. Signed ad-limit_891 covers the package including caption and CTA. The plan withholds all $120 despite the qualifying headline, caption and 8.82% rejection rate against 12%. | Assess the image and caption together. Fund ad_213 up to $120 and propose one change instead of varying both caption position and headline styling. |

### Remaining evaluator and generator gaps

- Removing the entire comparison array still returned PASS in all 14 requests containing “of media per arm”. The pricing pattern in `code/evaluation/checks.py` misses that wording. Recognize minimums separately from exact fees. Case_113 adds an unsupported $10 setup fee. Cases 122, 233, 352, 446 and 490 lack structured estimates despite pricing instructions. Validate feasibility against the final rollout and reconcile the rationale to the same amounts.
- In a local case_93 toolbox test, two `VERDICT: UNCERTAIN` observations allowed $155 for the silver phone. The saved case correctly funds the dark phone. In `code/tools.py:566-620` and `code/evaluation/checks.py:676-731`, require positive evidence for the applicable cue. Distinguish absent, ambiguous and conflicting verdicts. Review legacy observations before invalidating otherwise supported results.
- Case_126 now rejects a minimal comparison stub. Replacing both arms with nonexistent ad IDs and reporting 999999 outcomes still passed. `_validate_analyzed_comparison` accepts two distinct strings and any digit. Join arm deliveries to their actual ad IDs and check numerical claims.

### Verified artifacts and next steps

All 500 serialized plans match the CSV, with 569 allocations. The ZIP passes integrity testing and includes the new Python files. The retained ledger matches 1,236 calls, 5,908,097 tokens and $0.5933 across all 500 cases under the existing attribution convention. There are still 425 untagged legacy traces. Avoid an unrestricted resume on a free account. Add local regression tests for the cases above, regenerate affected plans through the API, re-evaluate all rows and refresh the archives. The new eligibility module and regression file were untracked at review time. Include both in the implementation commit. Transcript archives remain outstanding.

## Recheck of 951d3ec - 2026-12-13

**Hold submission for creative eligibility corrections.** This section supersedes earlier reviews. The deterministic evaluator returned 500 PASS, yet 14 of the 30 explicit follow-up requests fund a creative inconsistent with, or insufficiently supported by, the signed placement requirements. These account for $1,980 of recommended spend. The review used the catalog, original stills, body copy and sampled frames from the delivered windows. Frame sampling can establish visible cues but cannot rule out every fleeting cue. No provider calls or scored-file edits were made.

### High - Enforce creative eligibility before ranking

Each row identifies the signed ad-limit suffixes, current funding and the better-supported candidate. Both candidates pass the reported secondary check and the alternative has sufficient signed capacity. Times are seconds from the linked original. Verify full windows before regeneration, especially wrapper readability in case_397.

| Case | Limits | USD | Funded to recommended | Evidence |
|---|---|---:|---|---|
| case_71 | 819/820 | 150 | ad_201 to ad_200 | At 1.0 and 2.7 the runner faces the camera with the training caption. At 33.8 the cited ad_201 segment shows a side profile without that caption. |
| case_93 | 903/904 | 155 | ad_215 to ad_214 | The approved dark phone is in the Android-named asset. The funded iPhone-named asset shows silver. |
| case_127 | 795/796 | 145 | ad_197 to ad_196 | At 3.1 the unpriced “Same phones” message is visible. At 10.0 the funded version advertises $25. |
| case_228 | 813/814 | 145 | ad_199 to ad_198 | The populated weekly schedule appears at 7.6 and 10.9. The funded window ends at 5.2 during setup. |
| case_241 | 879/880 | 140 | ad_210 to ad_211 | The funded PDF cover says “for Financial Services”. The general cover omits that label. The rationale itself selects ad_211. |
| case_246 | 855/856 | 125 | ad_207 to ad_206 | At 1.3 the green-sweater speaker has no laptop in view in ad_206. The funded shot prominently features the laptop. |
| case_249 | 771/772 | 130 | ad_193 to ad_192 | The 10.005-second window exceeds the four-second maximum. The 3.9-second alternative shows the order-ahead message at 3.4. |
| case_268 | 831/832 | 130 | ad_203 to ad_202 | The setup dialog appears at 4.5. The funded clip shows generated notes at 9.5. |
| case_391 | 939/940 | 160 | ad_220 to ad_221 | At 7.6 the household asset shows a shared meal table. The funded asset shows solo counter preparation. |
| case_397 | 873/874 | 160 | ad_208 to ad_209 | At 0.5 “Salted Caramel Creme” is plainly legible in ad_209. The rider shot has a blurred wrapper at the same instant. |
| case_409 | 897/898 | 120 | ad_213 to ad_212 | The general anchoring still shows a tilted dresser with open drawers. The funded family-context still shows a safety headline. |
| case_455 | 921/922 | 120 | ad_216 to ad_217 | The catalog body copy of ad_216 is English. Only ad_217 uses the required Telugu copy. |
| case_456 | 789/790 | 160 | ad_195 to ad_194 | The Quick Share label appears at 9.8 and 11.0 in the later window. The funded opening features the cast. |
| case_536 | 849/850 | 140 | ad_205 to ad_204 | At 22.8 ad_204 shows the purple payment-links title. The funded ad shows checkout controls at 22.7 and 25.0. |

**Reproduction.** In memory, change only the allocation ad ID to the indicated alternative and run `evaluate_case_deterministic` with the original trace. Nine substitutions fail as suboptimal. Cases 228, 246, 397, 456 and 536 fail because the evaluator accepts only the trace's package menu. These probes isolate the scoring issue. Complete regenerated plans also need matching explanations, references and test designs.

**Cause and correction.** In `code/agent.py:265-280,365-378` inspection is a prompt instruction. The fallback can lock a plan without inspection or exclusions. Seventeen of the 30 traces lack an inspection call, including 71, 93, 126 and 241. Text-only requirements can be checked directly. Require affirmative evidence for mandatory visual conditions before ranking, restrict explicit inspection bounds to the relevant delivery, and withhold unsupported spending. Independently derive eligible options in `code/evaluation/checks.py` before objective or package checks. Test both the submitted and corrected choices. Avoid hardcoding the table into the implementation.

### Remaining validation and implementation gaps

- `code/evaluation/checks.py:385-412` checks completed IDs only. Replacing the analyzed object in case_126 with just status and ID still passes. Verify both arms, actual change, controls, metrics and decision consequence.
- Changing only `fits_deadline` to false in case_50 passes. Recompute from ad-limit_10 (January 28 plus one delivery day and two reporting days reaches January 31). The combined wrong-price and wrong-date test fails on price alone.
- `code/agent.py:508-557` accidentally nests extra reference processing inside the completed-test branch. Cases without completed tests lose model-supplied references. When parsing yields None, the branch can call `parsed.get` and raise an exception. Move reference handling under a parsed-dictionary guard independent of comparison availability.
- The reproduction command still uses default resume despite 436 untagged legacy traces. Avoid running it unbounded on a free account. Preserve the baseline, run local regressions, then regenerate affected cases selectively through the API and verify the assembled output. Transcript archives remain outstanding.

### Verified progress

All 500 unique rows and 571 allocations match the serialized trace plans. The archive passes integrity checks and matches the local implementation, reports, scored traces and ledger. All 96 completed comparison IDs are represented and all 30 explicit requests include proposals. Case_126 now cites an in-window group-chat cue, independently visible at 0.9. Earlier unknown-ad, partial-quote, empty-metrics, incomplete-proposal, inferior net-value, missing priced-test and false-price probes fail as expected. The old case_71 mutation to ad_201 is now a no-op because that ad is already funded.

The usage calculation reconciles under the saved run-tag convention. There are 436 legacy, 59 final_v2 and five final_v3 traces. Attributed usage totals 1,135 calls, 5,379,024 tokens and $0.5231 across all 500 IDs. A further 190 calls are separately disclosed. Legacy attribution still lacks unique attempt IDs.

## Final implementation review, 2026-12-13

**Verdict for commit 06b09e5: partial remediation.** This section supersedes the earlier baseline below. The saved output combines 437 legacy traces and 63 tagged `final_v2`. I reran the deterministic evaluator locally, without model calls. All 500 rows passed. This verifies the reported result for the saved rows. It does not establish how the revised generator performs on the 437 legacy cases.

### Confirmed improvements

- All 500 unique scored IDs match. All 571 allocations and the other CSV fields match the saved plans after CSV serialization. The existing code ZIP passes integrity testing and matches the local Python files, reports, 500 scored traces and usage ledger.
- The deterministic recommendation API reproduced all ten correct single bookings. The original four negative tests now fail as intended. All 30 explicit follow-up requests have a proposed entry. Case_71 now funds ad_200 and its trace describes forward-facing running and the training caption.
- The reconciler excludes future-only limits, and the generator separates governing and superseded rows. Source-ID filtering and literal null handling improved. The earlier 27 warnings no longer appear.

### High priority issues in the saved results

1. **Four completed comparisons are missing from the comparison field.** Matching 96 distinct case/comparison pairs available by cutoff to analyzed entries found omissions for `ab-test_71`, `ab-test_93`, `ab-test_126` and `ab-test_241`. Each corresponding case contains only a proposal. Some results appear in prose. Preserve both entries and verify both arms, changed element, controls, primary and secondary movement and the rollout consequence. The correction path in `code/agent.py` replaces the parsed response without validating that prior content survived.
2. **Case_126 attributes footage outside the delivered window to the winning edit.** The rationale cites 6-14 seconds for ad_199. Delivery_2015 covers 0-5.200 seconds (video-segment_546 through 548). The trace asks about the master without supplying window bounds. The opening cue may still support this allocation. Restrict claims to each delivered window and recheck the signed requirements in ad-limit_807/808. This review compared records and traces without independently viewing the media.
3. **Usage attribution is unresolved.** The reported 1,315 calls and 6,301,146 tokens include 165 untagged calls (825,978 tokens) for cases with replacement traces. Matching ledger rows to the saved trace's case and run tag yields 1,150 calls and 5,475,168 tokens. This is a diagnostic estimate because legacy rows lack attempt IDs. Preserve the gross totals, identify superseded work separately and reconcile retries before certifying final cost. Filtering to final_v2 alone drops 437 cases. The evaluator CLI lacks a run-ID option and hardcodes the reproduction flags in `code/evaluation/main.py`.

### Residual evaluator failures reproduced in memory

Each change below independently received PASS with the original traces. None was written to the CSV.

| Case | Accepted mutation | Required check |
|---|---|---|
| 36 | Fund ad_11 instead of higher-value ad_09, or withhold the full $125 | Independently verify the objective and signed contributions. |
| 71 | Switch the allocation to explicitly excluded ad_201 | Verify governing creative eligibility and exclusions for every funded pair. |
| 50 | Remove comparisons, or change the estimate to $1 and deadline flag to false | Read ad-limit_10. Two $22 arms plus $6 cost $50. January 28 plus one delivery day and two review days reaches January 31. |
| 63 | Fund $130.99 and leave $14.01 | Compare integer cents exactly against ad-limit_707 ($131). |

`code/evaluation/checks.py:249-256,426-512` still trusts trace constraints and shares reconciliation. Ordinary objectives lack independent optimization. Package enumeration uses trace legs and omits some feasibility checks when ranking alternatives. The comparison validator at lines 194-230 checks internal consistency without reconstructing prices and timing. Add the above tests alongside the original four. Independently reconstruct eligibility, exclusions, caps, audits and safety rules before scoring.

### Operational recommendations under the free-tier constraint

Keep the existing evidence. Harden and rerun local checks first. Regenerate only affected cases through the API when quota permits and reconcile the final per-case usage manifest. Avoid editing the CSV. The fingerprint in `code/traces.py` omits database and media identity and depends on a manual pipeline version. Default resume will miss 437 legacy checkpoints. Avoid an unbounded resume. The transcript archives remain outstanding before submission.

---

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
