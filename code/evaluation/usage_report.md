# Token Usage and Cost Analysis

- **Generated (UTC):** 2026-12-13T08:15:07Z
- **Requests in Run:** 500
- **Total Model Calls:** 1155 (retries: 1)
- **Total Tokens:** 5,360,184 (avg **10,720.4** tokens/request)
- **Estimated Total Cost:** **$0.5310** (avg **$0.001062**/request)
- **Reproduce Command:** `python code/main.py --input dataset/marketing_requests.csv --output output.csv --trace-dir code/traces/scored_run --model gemini-3.5-flash-lite`

## Per-Model Breakdown & Overall Totals

| Provider | Model | Calls | Input Tokens | Output Tokens | Thought Tokens | Cached Tokens | Total Tokens | Avg Tokens / Req | Est. Total Cost (USD) | Est. Cost / Req (USD) |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| google | `gemini-3.1-flash-lite` | 495 | 2,246,144 | 140,952 | 148,299 | 250,800 | 2,535,395 | 5,070.8 | $0.2220 | $0.000444 |
| google | `gemini-3.5-flash-lite` | 660 | 2,719,297 | 92,608 | 12,884 | 546,182 | 2,824,789 | 5,649.6 | $0.3090 | $0.000618 |
| **TOTAL** | **All Models** | **1155** | **4,965,441** | **233,560** | **161,183** | **796,982** | **5,360,184** | **10,720.4** | **$0.5310** | **$0.001062** |

## Generation vs. Evaluation Breakdown

| Phase | Calls | Total Tokens | Est. Cost (USD) |
|---|---:|---:|---:|
| Generation | 1155 | 5,360,184 | $0.5310 |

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
