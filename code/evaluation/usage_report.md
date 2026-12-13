# Token Usage and Cost Analysis

- **Generated (UTC):** 2026-12-13T11:11:53Z
- **Run ID Filter:** `all_records_in_run_ledger`
- **Models Used:** `gemini-3.1-flash-lite`, `gemini-3.5-flash-lite`
- **Requests in Run:** 500
- **Total Model Calls:** 1135 (retries: 0)
- **Total Tokens:** 5,379,024 (avg **10,758.0** tokens/request)
- **Estimated Total Cost (Final-Plan Attributed):** **$0.5231** (avg **$0.001046**/request)
- **Superseded / Re-run Work (Excluded Above):** 190 calls, 979,082 tokens, $0.0955
- **Gross Ledger Totals (All Attempts):** 1325 calls, 6,358,106 tokens, $0.6186
- **Reproduce Command:** `python code/main.py --input dataset/marketing_requests.csv --output output.csv --trace-dir code/traces/scored_run --workers 3 --resume`

## Per-Model Breakdown & Overall Totals

| Provider | Model | Calls | Input Tokens | Output Tokens | Thought Tokens | Cached Tokens | Total Tokens | Avg Tokens / Req | Est. Total Cost (USD) | Est. Cost / Req (USD) |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| google | `gemini-3.1-flash-lite` | 543 | 2,528,891 | 158,740 | 186,126 | 323,535 | 2,873,757 | 5,747.5 | $0.2499 | $0.000500 |
| google | `gemini-3.5-flash-lite` | 592 | 2,413,605 | 79,463 | 12,199 | 443,280 | 2,505,267 | 5,010.5 | $0.2732 | $0.000546 |
| **TOTAL** | **All Models** | **1135** | **4,942,496** | **238,203** | **198,325** | **766,815** | **5,379,024** | **10,758.0** | **$0.5231** | **$0.001046** |

## Generation vs. Evaluation Breakdown

| Phase | Calls | Total Tokens | Est. Cost (USD) |
|---|---:|---:|---:|
| Generation | 1135 | 5,379,024 | $0.5231 |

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
