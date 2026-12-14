# Token Usage and Cost Analysis

- **Generated (UTC):** 2026-12-14T07:22:45Z
- **Run ID Filter:** `all_records_in_run_ledger`
- **Models Used:** `gemini-3.1-flash-lite`, `gemini-3.5-flash-lite`
- **Requests in Run:** 500
- **Total Model Calls:** 1237 (retries: 1)
- **Total Tokens:** 5,928,583 (avg **11,857.2** tokens/request)
- **Estimated Total Cost (Final-Plan Attributed):** **$0.5966** (avg **$0.001193**/request)
- **Superseded / Re-run Work (Excluded Above):** 382 calls, 2,073,745 tokens, $0.2049
- **Gross Ledger Totals (All Attempts):** 1619 calls, 8,002,328 tokens, $0.8016
- **Reproduce Command:** `python code/main.py --input dataset\marketing_requests.csv --output output.csv --trace-dir code\traces\scored_run --workers 3 --resume`

## Per-Model Breakdown & Overall Totals

| Provider | Model | Calls | Input Tokens | Output Tokens | Thought Tokens | Cached Tokens | Total Tokens | Avg Tokens / Req | Est. Total Cost (USD) | Est. Cost / Req (USD) |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| google | `gemini-3.1-flash-lite` | 450 | 2,044,665 | 119,282 | 147,272 | 232,569 | 2,311,219 | 4,622.4 | $0.1994 | $0.000399 |
| google | `gemini-3.5-flash-lite` | 787 | 3,461,446 | 127,843 | 28,075 | 840,181 | 3,617,364 | 7,234.7 | $0.3973 | $0.000795 |
| **TOTAL** | **All Models** | **1237** | **5,506,111** | **247,125** | **175,347** | **1,072,750** | **5,928,583** | **11,857.2** | **$0.5966** | **$0.001193** |

## Generation vs. Evaluation Breakdown

| Phase | Calls | Total Tokens | Est. Cost (USD) |
|---|---:|---:|---:|
| Generation | 1237 | 5,928,583 | $0.5966 |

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
