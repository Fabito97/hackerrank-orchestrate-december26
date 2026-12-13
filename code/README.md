# Advertising Allocation Agent — Solution README

## Overview

This solution implements a **hybrid bounded tool-calling agent** (`code/agent.py`) paired with **deterministic SQLite/Decimal guardrails** (`code/evidence/`, `code/measurement/`, `code/allocation/`) and an **independent evaluator** (`code/evaluation/main.py`).

- **Deterministic Code** owns all SQLite joins, strict `as_of` cutoff enforcement, delivery-level outcome/secondary reconciliation, `Decimal` arithmetic, scope/ad/shared cap enforcement, fixed-package exact enumeration, budget reconciliation, and UTF-8/LF CSV/JSON serialization.
- **Gemini Tool-Calling Agent (`google-genai`)** interprets prose-only constraints (shared caps, signed per-product contributions, bounded quality audits, extra safety checks, fixed packages), inspects completed A/B comparisons, runs native multimodal inspection on image/video creatives (`code/creative/inspector.py`), prices proposed future tests, and writes grounded rationales and recommendations.

---

## Setup Instructions

1. **Python 3.11+** (verified on Python 3.14.7).
2. Create a virtual environment and install pinned dependencies:
   ```bash
   python -m venv .venv
   # Windows PowerShell:
   .\.venv\Scripts\python.exe -m pip install -r code/requirements.txt
   # macOS / Linux:
   ./.venv/bin/python -m pip install -r code/requirements.txt
   ```
3. Configure your Gemini API key in `.env` (see `.env.example` — never commit real keys):
   ```env
   GEMINI_API_KEY=your_gemini_api_key_here
   ```

---

## Reproduce `output.csv` (Single Command)

From the repository root containing `dataset/`:

```bash
python code/main.py --input dataset/marketing_requests.csv --output output.csv --trace-dir code/traces/scored_run --workers 3 --resume
```

- `--resume` reloads any completed per-case traces in `--trace-dir` without re-calling the API; omit `--resume` for a clean full rerun.
- Use `--no-llm` for a fast offline deterministic baseline check (37/37 exact allocation match on `dataset/sample_marketing_requests.csv`).

### Run the Independent Evaluator

```bash
python code/evaluation/main.py --input dataset/marketing_requests.csv --output-csv output.csv --trace-dir code/traces/scored_run --evaluation-md code/evaluation/evaluation.md --usage-report-md code/evaluation/usage_report.md
```

---

## How the Solution Uses Comparison Results

- `DatasetStore` (`code/evidence/store.py`) follows case `delivery_id`s into `ab_tests.sqlite` (filtered by `reported_on <= as_of`) and retrieves all arms of each linked `comparison_id`.
- `CaseToolbox.get_ab_comparisons()` (`code/tools.py`) joins each arm to its reconciled delivery spend, qualifying outcomes, and secondary rate so the agent reports what varied, what stayed fixed, and whether the comparison isolates an individual edit or compares full versions.
- For proposed future tests, `CaseToolbox.price_proposed_test()` computes `estimated_cost_usd` (`arm_cost * num_arms + setup_fee`), compares it to post-rollout `unallocated_budget_usd` (`fits_budget`), and checks delivery + reporting duration against any stated result deadline (`fits_deadline`), without deducting proposed test cost from `unallocated_budget_usd`.

---

## How the Independent Evaluator Reviews Decisions

`code/evaluation/main.py` opens its own fresh read-only SQLite connection (`?mode=ro`) and audits every row across three dimensions:

1. **Evidence:** Verifies CSV header, JSON array structure, campaign brief presence, valid `source_id`s in `evidence_refs_json`, and **zero post-cutoff leakage** against `excluded_records` (`reported_on > as_of`).
2. **Reasoning:** Independently recomputes primary and secondary metrics per `(ad_id, scope_id)` from SQLite and checks agreement on `value`, `status`, `operator`, `limit`, `meets_limit`, A/B `comparison_id`s, and proposed test pricing math.
3. **Decision:** Independently verifies `unallocated_budget_usd == budget_usd - sum(allocations)`, scope eligibility, `ad_source == "campaign"`, scope caps, ad limits, shared caps, and secondary-limit compliance. Optional `--llm-review` adds an independent Gemini qualitative audit using read-only `EVALUATOR_TOOL_DEFINITIONS`.

---

## Model Costs & Reproducibility Notes

- The final 500-case run used `gemini-3.5-flash-lite` and `gemini-3.1-flash-lite` via `google-genai` (see `evaluation/usage_report.md` for exact per-model call counts, token counts, averages per request, and estimated USD costs).
- **Reproducibility:** All numeric calculations, `as_of` filtering, cap enforcement, and budget reconciliation are 100% deterministic in Python (`Decimal`). Minor wording differences in free-text `rationale`, `creative_recommendations_json`, or `comparisons_json` can occur across fresh LLM runs due to model nondeterminism, while all dollar allocations and verified metrics remain locked by deterministic code.
