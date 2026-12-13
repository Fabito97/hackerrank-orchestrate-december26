# Token Usage and Cost Analysis

- **Generated (UTC):** 2026-12-13T12:07:24Z
- **Run ID Filter:** `all_records_in_run_ledger`
- **Models Used:** `gemini-3.1-flash-lite`, `gemini-3.5-flash-lite`
- **Requests in Run:** 500
- **Total Model Calls:** 1237 (retries: 1)
- **Total Tokens:** 5,926,924 (avg **11,853.8** tokens/request)
- **Estimated Total Cost (Final-Plan Attributed):** **$0.5964** (avg **$0.001193**/request)
- **Superseded / Re-run Work (Excluded Above):** 366 calls, 1,990,230 tokens, $0.1958
- **Gross Ledger Totals (All Attempts):** 1603 calls, 7,917,154 tokens, $0.7922
- **Reproduce Command:** `python code/main.py --input dataset\marketing_requests.csv --output output.csv --trace-dir code\traces\scored_run --workers 3 --resume`

## Per-Model Breakdown & Overall Totals

| Provider | Model | Calls | Input Tokens | Output Tokens | Thought Tokens | Cached Tokens | Total Tokens | Avg Tokens / Req | Est. Total Cost (USD) | Est. Cost / Req (USD) |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| google | `gemini-3.1-flash-lite` | 450 | 2,044,665 | 119,282 | 147,272 | 232,569 | 2,311,219 | 4,622.4 | $0.1994 | $0.000399 |
| google | `gemini-3.5-flash-lite` | 787 | 3,460,456 | 127,589 | 27,660 | 838,152 | 3,615,705 | 7,231.4 | $0.3971 | $0.000794 |
| **TOTAL** | **All Models** | **1237** | **5,505,121** | **246,871** | **174,932** | **1,070,721** | **5,926,924** | **11,853.8** | **$0.5964** | **$0.001193** |

## Generation vs. Evaluation Breakdown

| Phase | Calls | Total Tokens | Est. Cost (USD) |
|---|---:|---:|---:|
| Generation | 1237 | 5,926,924 | $0.5964 |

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
