# Architecture proposal for the advertising allocation agent

**Design for discussion · 12 December 2026 · No implementation yet**

## 1. The design in one page

Build one Python application with a tool-using agent, a set of calculation and decision functions, and a separately invoked evaluator. A batch runner calls the same recommendation API for each request. The application reads the supplied files directly and produces a plan plus a trace of the evidence and decisions for each case.

**The agent interprets the client's question and the creative. Code determines what the data and budget permit.** For example, the agent might recognize that the client requires a particular product to be visible. A media tool supplies the image or relevant video frames. The agent identifies where the product appears. The allocation function admits only placements with supported approval and computes their dollar amounts. The evaluator can then check both the observation and the arithmetic.

This division limits the number of model calls, keeps numerical decisions reproducible and lets us investigate disagreements one case at a time. The supplied SQLite databases already connect the relevant records through exact identifiers. A single process and read-only queries are sufficient for the proposed first version.

### Evidence behind the design

| Verified finding | Design consequence |
|---|---|
| 500 scored requests share 30 campaigns. Each request is a separate decision. | Reuse briefs and source data. Keep budgets, cutoffs, permissions and decisions separate by case. |
| The three objectives occur 418, 52 and 30 times for cost, net value and total outcomes respectively. | Start with cost per outcome. Give each objective its own calculation and tests. |
| 2,155 deliveries have 4,571 outcome rows and 2,193 secondary rows. Only 2,096 delivery IDs appear in secondary reports. | Resolve each report stream separately. A missing report must remain visible. |
| The 37 worked plans include 59 allocations and two decisions with no spend. | Support several placements and an empty allocation. Check that all dollars are accounted for. |
| Some financial terms, caps and approvals appear in prose. | Read the full question and relevant report notes before calculating a plan. |

See [our findings](FINDINGS.md) for the underlying examples and [the challenge statement](../problem_statement.md) for the requirements. The [nine decision families](../request_classification.csv) help select test cases. They are our analysis labels. The agent must infer each request's obligations from its source records, including overlapping tasks.

### Proposed information flow

```text
Request CSV + campaign brief
            |
            v
    Recommendation API  --->  Request requirements and evidence to fetch
                                         |
                     +-------------------+--------------------+
                     v                                        v
           Scopes, ads, limits,                      Comparison arms,
           deliveries and reports                    copy, images, video
                     |                                        |
                     v                                        v
           Reconciled measurements                   Approval and findings
                     +-------------------+--------------------+
                                         v
                             Feasible spending plans
                                         |
                                         v
                         Selected rollout and balance
                                         |
                                         v
                      Creative advice and proposed tests
                                         |
                                         v
                         Validated plan + case trace
                              |                |
                              v                v
                         output.csv      Independent evaluator
                                               ^
                                               |
                                     Original source records
```

The arrows show dependencies. The agent can request more evidence when a record points to a new restriction or comparison. A proposed experiment cannot supply evidence for today's spend.

## 2. Component responsibilities

| Component | Receives and produces | Why it is needed |
|---|---|---|
| Batch runner and recommendation API | One request and a dataset context → one plan, trace and usage record | Gives samples and scored requests the same execution path and keeps failures isolated. |
| Request interpreter | Structured fields, full question, brief and relevant notes → explicit decision requirements | Finds conditions absent from the CSV columns, such as a shared cap or a mandatory follow-up test. |
| Evidence tools | Case and record IDs, cutoff → dated source records with identifiers | Keeps selection and date filtering consistent across all model calls. |
| Measurement reconciler | Deliveries and reports → one assessment per delivery and metric, with supporting sources | Prevents duplicated spend, future leakage and confusion between provisional and final results. |
| Creative and experiment reviewer | Actual assets, approvals, measurement assessments and experiment design → approval findings, comparisons and potential edits | Distinguishes what can launch, what performed well and what caused a change. |
| Allocation engine | Assessed candidates, terms and objective → feasible alternatives, selected allocations and unused budget | Applies coupled limits and financial calculations consistently. |
| Recommendation writer and validator | Selected plan, evidence and remaining obligations → contract fields and rationale | Keeps the client explanation consistent with computed figures and source references. |
| Evaluator and run reporter | Original inputs, plan, trace and call usage → verdicts and cost report | Finds unsupported reasoning even when the final dollar amounts look plausible. |

### What travels between components

Use a small set of structured records. The following are proposed internal representations, separate from the required CSV layout.

- **Request requirements** contain case and campaign IDs, dates, objective, success definition, secondary checks, available budget, booking rules, required answers and source references for additional terms.
- **Delivery assessment** contains the delivery, ad and scope IDs, historical spend, underlying counts, status of each measurement, calculation and accepted or excluded report IDs with reasons.
- **Candidate** represents an ad in a scope. It points to the supporting deliveries and carries creative approval, active constraints, unresolved issues and comparison findings. Multiple delivery assessments may support one candidate.
- **Plan** records the purchased options, amounts, objective result, unused balance, reasons alternatives lost, future tests and claims linked to evidence.

Keep the measured facts, projected figures and proposed changes distinguishable throughout. A report identifier should survive from retrieval to the precise claim it supports.

## 3. How the agent uses tools

The application sets the case ID, campaign ID and cutoff once. The agent receives named tools with limited arguments. Each tool returns compact structured results and source IDs. Use parameterized, read-only SQLite queries and file reads restricted to the supplied dataset.

| Proposed tool | What it retrieves or computes | When to use it |
|---|---|---|
| `get_brief` | Match the campaign ID inside [campaign briefs](../dataset/campaign_briefs/) | Always. Confirm the outcome, audience and campaign context. |
| `list_opportunities` | `case_scopes` by case, `delivery_report` by scope, `ads` by ad, `ad_limits` by scope and ad | Always. Include zero-cap and excluded options with reasons. Preserve free-text terms and dates. |
| `get_reports` | Separate outcome and secondary histories by delivery ID, including measurement definitions and windows | Always for relevant deliveries. Keep candidate identity even if one report stream is absent. |
| `get_comparison` | Follow delivery IDs to `ab_tests`, then retrieve the complete comparison by ID, grouped by arm | When a comparison exists or is requested. Include every relevant delivery per arm. |
| `get_reference` | Explicitly named historical or peer delivery, ad, scope, reporting definition and dates | When a reference lies outside the case. Keep it separate from purchasable inventory. |
| `inspect_creative` | Catalog copy and CTA, image or video from `media_path`, dated `video_segment_metrics`, precise evidence locations | When approval, comparison, a new brief or an edit depends on content. |
| `assess_options` and `price_test` | Verified measurements, plan alternatives, remaining budget, test price and dates | After relevant facts are resolved. Return calculations the writer can cite. |

**Control of the loop.** The runner loads the brief and candidate inventory for every case. A language model reads those records with the request and returns a structured list of obligations, terms, source excerpts and targeted evidence needs. Deterministic functions retrieve reports and discover comparisons regardless of whether the model remembered to request them. The agent can request a focused follow-up for a missing reference, conflicting rule or ambiguous frame. Stop when the obligations are answered or the configured retry limit is reached.

Validate extracted amounts, units, dates, operators and IDs against the cited inputs. If a note appears to conflict with a structured requirement, preserve both and look for an explicit correction or scope distinction. Withhold only decisions that depend on an unresolved interpretation. Record open questions in the trace and surface material ones in the rationale.

## 4. Turn reporting history into usable measurements

1. **Apply the cutoff at retrieval.** Include historical deliveries and publications available by `as_of`. Resolve which reported terms are effective for the booking. Keep later report values out of the model context. A pending record can supply its expected settlement date. The decision deadline does not extend the evidence cutoff.
2. **Identify the qualifying event.** Match `success_event`, stage, population and measurement definition. Retain funnel activity for explanation. For a household outcome, four phone lines do not automatically represent four successful households.
3. **Resolve revisions.** Follow explicit client authority, signed corrections and replacement language. Use the latest applicable version among equivalent reports. Separate snapshots from additional activity. Preserve unresolved conflicts instead of selecting whichever count is largest.
4. **Calculate independently.** Count spend once per delivery. Compute primary cost from qualifying outcomes, and the secondary percentage from its own numerator and denominator. Compare unrounded values with the stated operator. Use decimal money or integer cents and round only as the request requires.
5. **Pool only compatible observations.** Check population overlap, event definitions, windows, placement and experimental assignment. For a valid combined rate, divide summed numerators by summed denominators. Apply per-placement or combined limits at the level specified by the client.

Use the [published metric statuses](../dataset/output_json.md) of `confirmed`, `pending`, `unavailable`, `partial_window` and `projected`. Keep confirmed zero outcomes as zero in the supporting counts. Cost per zero outcomes is undefined. Emit a null value with the appropriate status. Use a null secondary pass flag when the evidence cannot decide. “Superseded” and “conflicting” are internal reasons for handling records.

**Why the cutoff belongs here.** In case_247, outcome-report_2056 gives 140 verified publications by August 27. The signed replacement, outcome-report_2059, arrives August 28. The August 27 forecast uses 140. Loading both numbers into an unrestricted model prompt risks using information a client could not have known.

**When incomplete evidence is usable.** For a bounded audit, compute the best and worst results and the remaining tolerance under the client's rule. In cases 642 and 643, two checks remain out of 100. Zero known errors permits a worst case of 2%, while one permits 3%. Only the first clears the 2% worst-case requirement. Neither calculation establishes the other booking conditions.

## 5. Inspect the creative and interpret experiments

Run this review **before allocation** whenever it affects eligibility or which historical performance applies. Finish optional new ideas and test feasibility after the rollout is priced.

### Placement approval

Read the signed placement condition alongside the actual delivered copy, CTA and asset. For images, identify the relevant text, object or crop. For videos, map the delivery's reported segments to the original media timeline. Inspect frames at the boundaries and around the disputed detail, then sample more densely if needed. Inspect audio when it changes the answer. Preserve exact intervals, gaps and timestamps. Segment counts describe engagement and cannot establish what appears on screen.

For example, case_391 includes a meal-table visibility requirement in `ad-limit_939`. For delivery_2229, segments `video-segment_615` through `video-segment_617` span 4.900–10.500 seconds. The reviewer must inspect that portion of the linked Amazon asset and the other arm's own footage before deciding approval. These records establish the inspection task. The visual finding is still unverified.

If a required cue cannot be verified, flag the affected candidate and try a targeted reinspection. A technical decoding failure must be visible to the evaluator. A filename or a peer's imagery cannot certify the client's ad.

### Completed tests and benchmarks

Recover each arm's actual deliveries, assignment method, spend, qualifying outcomes, secondary counts and settlement status. Compare the catalog and what played with the experiment notes. Record what varied and what stayed fixed, including audience, placement, offer and date. For translation claims, check both copy language and audience language.

If several features changed, explain the observed difference between the full versions. Give credit to an individual edit only when the comparison isolates it. Report whether the result changes funding under the current restrictions. For a peer or historical reference, compare goal, audience and measurement window before borrowing a numerical target. A specific creative detail can still inspire a test.

### Future work for the client

A proposed test names the control, one change, fixed conditions and the result on both metrics that would justify switching. A new creative brief describes the scene or image, headline, copy and CTA, with cited observations behind the idea. Label the expected benefit as a hypothesis.

Price both arms and one-time fees against the **post-rollout balance**. Include enrollment or sample size, delivery and reporting time when relevant. Only assess a result deadline when the request supplies one. Case_153 needs at least $24 per arm plus $12 setup, or $60. The proposal does not reserve those dollars in today's allocations.

## 6. Choose the allocation

First remove unsupported purchases, keeping the reason for each exclusion. Check campaign ownership, market, audience, placement, creative clearance, evidence thresholds and any mandatory independent audits. A zero scope cap leaves no spend room even for an eligible audience. Defer account-wide requirements until the entire plan can be checked.

| Client objective | Proposed decision method |
|---|---|
| Minimize cost per outcome | For independent divisible placements with comparable evidence, rank by confirmed cost and allocate supported spend up to applicable caps. Explain any unused budget. |
| Maximize confirmed outcomes | Compare total qualifying counts across allowed bookings. Use quoted projections or the client's specified forecast and rounding. Never prorate a fixed package unless explicitly permitted. |
| Maximize net value | Apply the signed per-unit or per-basket contribution to supported quantities. Deduct media and outstanding incentives once. Compare net totals, including the option of holding money when permitted. |

**Coupled decisions.** If packages overlap, purchases share a cap, or the secondary limit applies to a combined population, compare complete feasible plans. For small fixed menus, enumerate permitted combinations including no purchase where allowed. In case_293, the two-market bundle overlaps the individual buys. Calculate combined expected uninstalls over combined installs for each permitted plan. An isolated city rate cannot settle the account-wide question.

For divisible, interacting caps, use a small constrained optimizer only if inspection shows simple ranking cannot guarantee a valid choice. Represent dollars, fixed purchases and shared capacities explicitly. Test against exhaustive small examples. Never extrapolate historical volume into a guaranteed forecast. If signed rules leave the scaling method or capacity conversion unclear, state the limitation and avoid unsupported amounts.

**Proposed defaults for discussion.** Prefer the client's explicit tie-break or spending instruction. For equally supported, equivalent plans, prefer lower spend, then stable ad and scope ID order for reproducibility. Ranking historical cost for divisible buys assumes that past efficiency is informative within approved limits. It does not establish the return on every additional dollar.

## 7. Write the plan and validate it

The writer receives the chosen allocations, computed metrics, rejected alternatives, creative observations, comparison results and evidence IDs. The model explains the trade-offs and outstanding questions. The serializer owns all amounts, statuses and identifiers. Validate the explanation against those facts before export.

| Required column | Source |
|---|---|
| `case_id` | Original request |
| `allocations_json` | Funded ad variant, nested scope ID and USD amount per placement |
| `unallocated_budget_usd` | Request budget less rollout allocations only |
| `decision_metrics_json` | Relevant alternatives, primary and secondary values, units, statuses and limit checks |
| `creative_recommendations_json` | What to keep, edit or make, with specific references |
| `comparisons_json` | Analyzed arms and findings, or proposed design, decision rule and applicable feasibility fields |
| `evidence_refs_json` | Source ID and the precise claim each record supports |
| `rationale` | Why this plan fits the objective and constraints, and what could change it |

Use arrays for all five JSON fields, including `[]` when empty. Validate the [exact header](../dataset/output.csv), parse each embedded array and compare case IDs against the input set. The 500 IDs need not be consecutive. Generate the root CSV through the recommendation API. Fix defects in the solution and rerun rather than editing rows.

### One complete pass through the system

For Starbucks [sample case_01](../dataset/sample_marketing_requests.csv), the interpreter records $180, a June 5 cutoff, a 10% uninstall ceiling and requests for a completed comparison and an opening-shot test.

| Step | Result passed forward |
|---|---|
| Retrieve | Boston scope_110 and Seattle scope_29, deliveries 01–04, ad-limit_01, Boston ab-test_01 and Seattle media evidence |
| Reconcile | Seattle delivery_03 spent $90 for 15 qualifying orders, or $6 each. One uninstall among 30 installs gives 3.33%. Seattle text has a pending review. |
| Compare | Boston video costs $6 per order but fails at 12%. Boston text costs $9 and passes at 4%. |
| Allocate | Boston text receives $55 under the ad limit. Seattle video receives $110 under the scope cap. Leave $15. |
| Advise | The [worked answer](../dataset/sample_output.csv) proposes testing the phone shot at 00:03–00:04. The agent should verify that shot against the media and cite video-segment_02. |
| Review | Check the $165 total, evidence dates, both Boston arms, the pending Seattle result and the test decision rule. |

This walkthrough specifies expected behavior from a supplied example. The application has not run it yet.

## 8. Evaluate the whole decision

Run the evaluator separately against the original files, case trace and serialized output. It may share the schema and read-only file access. Independently reconstruct the critical calculations and checks from source IDs so a mistaken agent flag cannot certify itself.

| Review | What the evaluator checks |
|---|---|
| Evidence | Retrieve the correct brief and scopes independently. Look for omitted alternatives and comparisons. Verify dates, ownership, cited IDs, superseded records and relevant media windows. |
| Reasoning | Recompute costs, contributions, rates, bounds and projections. Check denominators, arm membership and pooling. Match claimed creative changes to actual differences. Verify test costs and timing. |
| Decision | Reapply limits and booking combinations, compare supported alternatives, balance dollars, check the exact output contract and confirm each requested deliverable is present. |

Use deterministic checks for numeric and structural claims. For a material visual or causal claim that remains uncertain, give a separate review pass the original evidence and claim. Record the specific disagreement. Treat unsupported facts and failed constraints as failures. Flag unresolved interpretation for review instead of silently passing it. Suggested verdicts are **pass**, **fail** and **needs review** with reasons and relevant trace steps. The published contract requires a verdict per case and does not prescribe these labels.

**Trace contents.** Keep request and source identifiers, tool inputs and returned evidence, excluded-record reasons, extracted terms, calculations, feasible options, selection reasons, media references, final plan, validation failures and retry outcomes. Log observable actions and concise justifications. Exclude credentials and sensitive configuration.

## 9. Delivery plan and open assumptions

### Build in reviewable increments

1. **Prove the data path.** Reproduce sample cases 01 and 19 from source records, including rejected options, pending reports and unused dollars. Add independent checks alongside each calculation.
2. **Cover decision rules.** Exercise all 37 samples. Add focused checks for corrections (247), shared caps (82), fixed menus (293), net value (36) and opposing uncertainty decisions (642 and 643). Use scored questions as scenarios without hard-coding their answers.
3. **Add media and experiment review.** Test the difference between choosing a version and crediting a feature with sample 32. Exercise a served window (391) and a priced proposal (153). Check ambiguous visual claims manually during development.
4. **Run and audit.** Pilot a mix of cases to measure costs, latency and failure rates. Then run all 500, evaluate the actual traces, and check exact case coverage, JSON validity and budget reconciliation. Repair the cause of failures and rerun the final generation.

### Assumptions to verify before committing dependencies

- **Runtime and API.** Python follows the supplied starter. The inspected [submission guide](../SUBMISSION.md) requires generation through the solution's API but specifies no transport. We propose one callable recommendation interface used by the CLI. Confirm whether an HTTP adapter is required and verify the available Python and media runtimes.
- **Model and budget.** Provider, model, available credentials, time allowance and price ceiling remain open. Start with one structured interpretation pass and one writing pass where needed. Add focused media or review calls only when evidence warrants them. Measure the pilot before setting concurrency and retry limits.
- **Optimization.** Small purchasing menus appear suitable for enumeration. Verify menu sizes, overlapping constraints and supported forecast rules before adding a solver. Avoid a separate service for each decision family.
- **Caching and recovery.** Cache immutable briefs and media observations by asset identity, time bounds and inspection settings. Keep dated evidence and decisions case-specific. Retry transient failures within a bound. If a required tool still fails, record a run failure and resolve it before submission. Missing business evidence can justify holding spend. A broken tool cannot establish that evidence is missing.

### Run artifacts

Keep the implementation under `code/`. The final run produces root `output.csv`, scored case traces, `evaluation/evaluation.md` with one verdict per case, and `evaluation/usage_report.md` inside the code archive. Capture calls, model and provider, input and output tokens and estimated spend, including retries and model-assisted review. Distinguish generation and review totals and report per-model totals, overall totals and averages per request for the same run. Document pricing assumptions and the command to reproduce the CSV.

Follow [SUBMISSION.md](../SUBMISSION.md) for packaging. Keep the development transcript and exported coding sessions separate from the scored agent traces. Leave kickoff inputs intact and generated submission artifacts out of version control.
