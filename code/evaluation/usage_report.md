# Token Usage and Cost Analysis

- **Generated (UTC):** 2026-12-13T10:13:14Z
- **Run ID Filter:** `all_records_in_run_ledger`
- **Models Used:** `gemini-3.1-flash-lite`, `gemini-3.5-flash-lite`
- **Requests in Run:** 500
- **Total Model Calls:** 1315 (retries: 1)
- **Total Tokens:** 6,301,146 (avg **12,602.3** tokens/request)
- **Estimated Total Cost:** **$0.6133** (avg **$0.001227**/request)
- **Reproduce Command:** `python code/main.py --input dataset/marketing_requests.csv --output output.csv --trace-dir code/traces/scored_run --workers 3 --resume`

## Per-Model Breakdown & Overall Totals

| Provider | Model | Calls | Input Tokens | Output Tokens | Thought Tokens | Cached Tokens | Total Tokens | Avg Tokens / Req | Est. Total Cost (USD) | Est. Cost / Req (USD) |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| google | `gemini-3.1-flash-lite` | 640 | 3,001,889 | 189,981 | 217,010 | 400,266 | 3,408,880 | 6,817.8 | $0.2971 | $0.000594 |
| google | `gemini-3.5-flash-lite` | 675 | 2,784,572 | 94,275 | 13,419 | 560,330 | 2,892,266 | 5,784.5 | $0.3162 | $0.000632 |
| **TOTAL** | **All Models** | **1315** | **5,786,461** | **284,256** | **230,429** | **960,596** | **6,301,146** | **12,602.3** | **$0.6133** | **$0.001227** |

## Generation vs. Evaluation Breakdown

| Phase | Calls | Total Tokens | Est. Cost (USD) |
|---|---:|---:|---:|
| Generation | 1315 | 6,301,146 | $0.6133 |

## Pricing Assumptions (USD per 1M Tokens)

| Model | Input ($ / 1M) | Output ($ / 1M) |
|---|---:|---:|
| `gemini-3.1-flash-lite` | $0.08 | $0.30 |
| `gemini-3.5-flash-lite` | $0.10 | $0.40 |
| `gemini-4-carbon` | $2.50 | $15.00 |
| `gemini-4-hydrogen` | $0.50 | $3.00 |
| `gemini-4-neon` | $1.25 | $10.00 |
| `gemma-4-26b-a4b-it` | $0.04 | $0.12 |
| `gemma-4-31b-it` | $0.05 | $0.15 |
