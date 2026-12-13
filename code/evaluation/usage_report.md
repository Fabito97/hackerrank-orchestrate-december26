# Token Usage and Cost Analysis

- **Generated (UTC):** 2026-12-13T11:54:34Z
- **Run ID Filter:** `all_records_in_run_ledger`
- **Models Used:** `gemini-3.1-flash-lite`, `gemini-3.5-flash-lite`
- **Requests in Run:** 500
- **Total Model Calls:** 1236 (retries: 1)
- **Total Tokens:** 5,908,097 (avg **11,816.2** tokens/request)
- **Estimated Total Cost (Final-Plan Attributed):** **$0.5933** (avg **$0.001187**/request)
- **Superseded / Re-run Work (Excluded Above):** 333 calls, 1,828,534 tokens, $0.1790
- **Gross Ledger Totals (All Attempts):** 1569 calls, 7,736,631 tokens, $0.7723
- **Reproduce Command:** `python code/main.py --input dataset\marketing_requests.csv --output output.csv --trace-dir code\traces\scored_run --workers 3 --resume`

## Per-Model Breakdown & Overall Totals

| Provider | Model | Calls | Input Tokens | Output Tokens | Thought Tokens | Cached Tokens | Total Tokens | Avg Tokens / Req | Est. Total Cost (USD) | Est. Cost / Req (USD) |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| google | `gemini-3.1-flash-lite` | 461 | 2,094,289 | 124,277 | 153,577 | 242,673 | 2,372,143 | 4,744.3 | $0.2048 | $0.000410 |
| google | `gemini-3.5-flash-lite` | 775 | 3,388,952 | 123,886 | 23,116 | 823,954 | 3,535,954 | 7,071.9 | $0.3885 | $0.000777 |
| **TOTAL** | **All Models** | **1236** | **5,483,241** | **248,163** | **176,693** | **1,066,627** | **5,908,097** | **11,816.2** | **$0.5933** | **$0.001187** |

## Generation vs. Evaluation Breakdown

| Phase | Calls | Total Tokens | Est. Cost (USD) |
|---|---:|---:|---:|
| Generation | 1236 | 5,908,097 | $0.5933 |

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
