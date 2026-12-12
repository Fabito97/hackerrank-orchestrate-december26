# Advertising allocation agent | Pre-implementation findings

12 December 2026 · Business and evidence review

For each client request, recommend **which ad to fund, where to run it, how much to commit now, and what evidence would change that decision**. The evaluator must be able to reconstruct the decision from the records available at the time. A correct allocation can still have an unsupported explanation.

Use the [challenge statement](problem_statement.md) and [JSON field guide](dataset/output_json.md) for the official contract. The classifications and reconciliation approach below describe our working interpretation. No scored run has been performed.

## 1. Read the request before ranking ads

The [500 scored requests](dataset/marketing_requests.csv) cover 30 campaigns. A campaign provides shared context. Each case defines a separate decision with its own budget, cutoff, constraints and deliverables. Read the question alongside the structured fields. For example, case_36 gives product-specific contribution values in prose, and case_429 adds a separate zero-misroute rule.

| Objective | Cases | How to compare eligible choices |
|---|---:|---|
| `cost_per_outcome` | 418 | Minimize spend divided by qualifying outcomes. With zero outcomes, cost per acquisition is undefined. |
| `net_value` | 52 | Maximize contribution after applicable incentives and media spend. Check which costs the signed terms already include. |
| `max_confirmed_outcomes` | 30 | Maximize total qualifying outcomes within the allowed purchases. Use the requested forecast method and rounding where specified. |

There are 30 distinct success events and 33 secondary metrics. Of the 500 secondary limits, 490 are ceilings (`<=`) and 10 are floors (`>=`). Equality passes both. Check any additional requirements in the question.

### Decision families

The [case index](request_classification.csv) assigns each request one main family for navigation. These are analyst labels. A request can require several kinds of work, and its objective applies across all of them.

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

Each SQLite file under [dataset](dataset/) contains a table of the same name. Start with the request and keep the identifiers throughout the review.

| Starting point | Lookup | Business meaning |
|---|---|---|
| `campaign_id` | [Campaign briefs](dataset/campaign_briefs/) by ID inside the brief | Audience, overall goal and qualifying event |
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

In [sample request](dataset/sample_marketing_requests.csv) case_01, Starbucks has $180, a June 5 cutoff and a 10% seven-day uninstall ceiling. Count first fulfilled app orders after an attributed install.

| Market and scope | Ad and delivery | Cost per order | Uninstalls | Allocation and reason |
|---|---|---:|---:|---|
| Boston, scope_110 | ad_13, delivery_01 | $6 | 12% | $0, exceeds ceiling |
| Boston, scope_110 | ad_12, delivery_02 | $9 | 4% | $55, ad-limit_01 restricts the $70 scope |
| Seattle, scope_29 | ad_13, delivery_03 | $6 | 3.33% | $110, scope cap |
| Seattle, scope_29 | ad_12, delivery_04 | $10 | Pending | $0, no settled rate by cutoff |

For delivery_03, $90 divided by 15 fulfilled orders (outcome-report_06) gives $6. The 30 installations (outcome-report_05) explain the denominator for the uninstall check, 1 of 30 (secondary-report_03). For delivery_04, secondary-report_04 was pending on June 5. The zero in secondary-report_05 arrived June 8.

The [worked plan](dataset/sample_output.csv) commits $165 and leaves **$15 unallocated**. It separately proposes testing the phone shot at 00:03–00:04 as the opening (video-segment_02). The shot is a test idea. Its effect on fulfilled orders remains unproven.

Across all 37 worked plans, budgets reconciled and all 59 funded ad/scope pairs matched decision metrics and eligible campaign deliveries with outcome and secondary records. Two plans withheld all spend. These checks establish consistency of the links and arithmetic. Independent recalculation of every metric, creative claim and recommendation remains open.

## 5. Explain changes and tests

- For completed comparisons, report both groups, assignment, what changed, what stayed fixed, both metrics and the effect on today's decision. When multiple elements changed, limit the conclusion to the complete versions. Check both copy and audience settings for language claims.
- Inspect the actual served creative and cite the exact line, visible detail or timestamp from the original media. Include playback bounds when relevant. Use peer results as benchmarks only with comparable goals, audiences and windows. A peer detail can still inspire a test.
- For a future test, specify the change, control, fixed conditions and switching rule on both metrics. Check both arms, one-time fees, delivery and reporting time when applicable. In case_153, two $24 arms plus $12 setup require $60 after rollout. Proposed test costs do not reduce the reported unallocated rollout budget.

## 6. Implementation and evaluation checklist

1. Capture each obligation from the question and structured fields. Keep accepted and rejected record IDs, cutoff decisions, calculations and unresolved issues in the trace.
2. Generate one row per scored case through the API. Match the [header](dataset/output.csv). Use arrays for allocations, decision metrics, creative recommendations, comparisons and evidence references. Use `[]` for empty arrays. Explain the decision in `rationale`. Reconcile `unallocated_budget_usd` to the case budget minus rollout allocations.
3. Independently check evidence, reasoning and decision. Recompute metrics from source rows, verify each material claim and confirm the answer covers every client question. Test the worked cases above before the full run.
4. Follow [submission instructions](SUBMISSION.md). Include scored traces, one reasoned verdict per scored case in `evaluation/evaluation.md`, and model calls, tokens and costs for the final run in `evaluation/usage_report.md`. Keep the dataset intact. Fix discrepancies at the source and regenerate the CSV.
