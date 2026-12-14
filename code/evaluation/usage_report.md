# Token Usage and Cost Analysis

- **Generated (UTC):** 2026-12-14T07:34:36Z
- **Run ID Filter:** `all_records_in_run_ledger`
- **Models Used:** `gemini-3.1-flash-lite`, `gemini-3.5-flash-lite`
- **Requests in Run:** 500
- **Total Model Calls:** 1236 (retries: 1)
- **Total Tokens:** 5,924,065 (avg **11,848.1** tokens/request)
- **Estimated Total Cost (Final-Plan Attributed):** **$0.5962** (avg **$0.001192**/request)
- **Superseded / Re-run Work (Excluded Above):** 388 calls, 2,105,823 tokens, $0.2085
- **Gross Ledger Totals (All Attempts):** 1624 calls, 8,029,888 tokens, $0.8047
- **Reproduce Command:** `python code/main.py --input dataset\marketing_requests.csv --output output.csv --trace-dir code\traces\scored_run --workers 3 --resume`

## Per-Model Breakdown & Overall Totals

| Provider | Model | Calls | Input Tokens | Output Tokens | Thought Tokens | Cached Tokens | Total Tokens | Avg Tokens / Req | Est. Total Cost (USD) | Est. Cost / Req (USD) |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| google | `gemini-3.1-flash-lite` | 450 | 2,044,665 | 119,282 | 147,272 | 232,569 | 2,311,219 | 4,622.4 | $0.1994 | $0.000399 |
| google | `gemini-3.5-flash-lite` | 786 | 3,456,619 | 127,878 | 28,349 | 838,164 | 3,612,846 | 7,225.7 | $0.3968 | $0.000794 |
| **TOTAL** | **All Models** | **1236** | **5,501,284** | **247,160** | **175,621** | **1,070,733** | **5,924,065** | **11,848.1** | **$0.5962** | **$0.001192** |

## Generation vs. Evaluation Breakdown

| Phase | Calls | Total Tokens | Est. Cost (USD) |
|---|---:|---:|---:|
| Generation | 1236 | 5,924,065 | $0.5962 |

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
