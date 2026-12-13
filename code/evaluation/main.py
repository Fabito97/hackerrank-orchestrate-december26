"""Independent Evaluator CLI — verifies Evidence, Reasoning, and Decision and writes reports."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

# Ensure code/ is importable when invoked as `python code/evaluation/main.py`
EVAL_DIR = Path(__file__).resolve().parent
CODE_DIR = EVAL_DIR.parent
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

from agent import DEFAULT_MODEL, MODEL_PRICING_PER_1M, UsageTracker
from creative import CreativeInspector
from evaluation.checks import (
    CaseVerdict,
    IndependentLLMAuditor,
    evaluate_case_deterministic,
)
from evidence import DatasetStore, load_requests
from writer import OUTPUT_COLUMNS


def write_evaluation_md(
    verdicts: list[CaseVerdict],
    output_path: Path,
    input_csv: str,
    evaluated_csv: str,
    header_errors: list[str],
) -> None:
    """Write one reasoned verdict per evaluated case_id to evaluation.md."""
    pass_n = sum(1 for v in verdicts if v.verdict == "PASS")
    review_n = sum(1 for v in verdicts if v.verdict == "NEEDS_REVIEW")
    fail_n = sum(1 for v in verdicts if v.verdict == "FAIL")

    lines: list[str] = [
        "# Independent Agent Evaluation Report",
        "",
        f"- **Generated (UTC):** {datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')}",
        f"- **Input Requests:** `{input_csv}`",
        f"- **Evaluated Output:** `{evaluated_csv}`",
        f"- **Total Cases Evaluated:** {len(verdicts)}",
        f"- **Summary:** **{pass_n} PASS** | **{review_n} NEEDS_REVIEW** | **{fail_n} FAIL**",
        "",
    ]

    if header_errors:
        lines.append("## Contract / Coverage Errors")
        lines.append("")
        for err in header_errors:
            lines.append(f"- {err}")
        lines.append("")

    lines.extend(
        [
            "## Per-Case Verdicts",
            "",
            "| `case_id` | Verdict | Evidence | Reasoning | Decision | Notes |",
            "|---|---|---|---|---|---|",
        ]
    )

    for v in verdicts:
        ev = "PASS" if v.evidence_ok else "FAIL"
        rs = "PASS" if v.reasoning_ok else "FAIL"
        dc = "PASS" if v.decision_ok else "FAIL"
        notes_parts: list[str] = []
        if v.failures:
            notes_parts.append("Failures: " + "; ".join(v.failures))
        if v.warnings:
            notes_parts.append("Warnings: " + "; ".join(v.warnings))
        if v.llm_review_note:
            notes_parts.append("LLM Audit: " + v.llm_review_note)
        note_str = " | ".join(notes_parts) if notes_parts else "All independent checks passed."
        note_str = note_str.replace("|", "\\|").replace("\n", " ")
        lines.append(f"| `{v.case_id}` | **{v.verdict}** | {ev} | {rs} | {dc} | {note_str} |")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_usage_report_md(
    usage_jsonl_paths: list[Path],
    output_path: Path,
    num_requests: int,
    rerun_command: str,
    run_id: Optional[str] = None,
    trace_dir: Optional[Path] = None,
) -> None:
    """Aggregate token and cost metrics from usage.jsonl into evaluation/usage_report.md,
    distinguishing final-plan attributed calls from superseded re-run work."""
    # Map each saved trace's case_id -> run_id (None for legacy untagged traces)
    saved_trace_run: dict[str, Optional[str]] = {}
    if trace_dir is not None and trace_dir.exists():
        for p in trace_dir.glob("case_*.json"):
            try:
                d = json.loads(p.read_text(encoding="utf-8"))
                cid = (d.get("request") or {}).get("case_id")
                if cid:
                    saved_trace_run[str(cid)] = d.get("run_id")
            except Exception:  # noqa: BLE001
                continue

    records: list[dict[str, Any]] = []
    superseded_calls = 0
    superseded_tokens = 0
    superseded_cost = 0.0
    gross_calls = 0
    gross_tokens = 0
    gross_cost = 0.0

    for p in usage_jsonl_paths:
        if p.exists():
            for line in p.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line:
                    try:
                        rec = json.loads(line)
                        gross_calls += 1
                        gross_tokens += int(rec.get("total_tokens", 0) or 0)
                        gross_cost += float(rec.get("estimated_cost_usd", 0.0) or 0.0)

                        if run_id:
                            if rec.get("run_id") != run_id:
                                superseded_calls += 1
                                superseded_tokens += int(rec.get("total_tokens", 0) or 0)
                                superseded_cost += float(rec.get("estimated_cost_usd", 0.0) or 0.0)
                                continue
                        elif saved_trace_run:
                            cid = str(rec.get("case_id", ""))
                            t_rid = saved_trace_run.get(cid)
                            r_rid = rec.get("run_id")
                            matched = (t_rid is None and r_rid in (None, "default")) or (
                                t_rid is not None and r_rid == t_rid
                            )
                            if not matched:
                                superseded_calls += 1
                                superseded_tokens += int(rec.get("total_tokens", 0) or 0)
                                superseded_cost += float(rec.get("estimated_cost_usd", 0.0) or 0.0)
                                continue
                        records.append(rec)
                    except json.JSONDecodeError:
                        continue

    denom = max(num_requests, 1)
    by_model: dict[tuple[str, str], dict[str, Any]] = defaultdict(
        lambda: {
            "calls": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "thought_tokens": 0,
            "cached_tokens": 0,
            "total_tokens": 0,
            "retries": 0,
            "cost_usd": 0.0,
        }
    )
    by_phase: dict[str, dict[str, Any]] = defaultdict(
        lambda: {"calls": 0, "total_tokens": 0, "cost_usd": 0.0}
    )

    for r in records:
        key = (r.get("provider", "google"), r.get("model", "unknown"))
        agg = by_model[key]
        agg["calls"] += 1
        agg["input_tokens"] += int(r.get("input_tokens", 0) or 0)
        agg["output_tokens"] += int(r.get("output_tokens", 0) or 0)
        agg["thought_tokens"] += int(r.get("thought_tokens", 0) or 0)
        agg["cached_tokens"] += int(r.get("cached_tokens", 0) or 0)
        agg["total_tokens"] += int(r.get("total_tokens", 0) or 0)
        agg["retries"] += int(r.get("retries", 0) or 0)
        agg["cost_usd"] += float(r.get("estimated_cost_usd", 0.0) or 0.0)

        stage = str(r.get("stage", "agent"))
        phase = "Evaluation" if stage.startswith("evaluator") else "Generation"
        by_phase[phase]["calls"] += 1
        by_phase[phase]["total_tokens"] += int(r.get("total_tokens", 0) or 0)
        by_phase[phase]["cost_usd"] += float(r.get("estimated_cost_usd", 0.0) or 0.0)

    tot_calls = sum(v["calls"] for v in by_model.values())
    tot_in = sum(v["input_tokens"] for v in by_model.values())
    tot_out = sum(v["output_tokens"] for v in by_model.values())
    tot_th = sum(v["thought_tokens"] for v in by_model.values())
    tot_ca = sum(v["cached_tokens"] for v in by_model.values())
    tot_tok = sum(v["total_tokens"] for v in by_model.values())
    tot_ret = sum(v["retries"] for v in by_model.values())
    tot_cost = sum(v["cost_usd"] for v in by_model.values())

    models_used = sorted({mod for _, mod in by_model.keys()})
    routing_note = ", ".join(f"`{m}`" for m in models_used) if models_used else "none"
    lines: list[str] = [
        "# Token Usage and Cost Analysis",
        "",
        f"- **Generated (UTC):** {datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')}",
        f"- **Run ID Filter:** `{run_id or 'all_records_in_run_ledger'}`",
        f"- **Models Used:** {routing_note}",
        f"- **Requests in Run:** {num_requests}",
        f"- **Total Model Calls:** {tot_calls} (retries: {tot_ret})",
        f"- **Total Tokens:** {tot_tok:,} (avg **{tot_tok / denom:,.1f}** tokens/request)",
        f"- **Estimated Total Cost (Final-Plan Attributed):** **${tot_cost:.4f}** (avg **${tot_cost / denom:.6f}**/request)",
        f"- **Superseded / Re-run Work (Excluded Above):** {superseded_calls} calls, {superseded_tokens:,} tokens, ${superseded_cost:.4f}",
        f"- **Gross Ledger Totals (All Attempts):** {gross_calls} calls, {gross_tokens:,} tokens, ${gross_cost:.4f}",
        f"- **Reproduce Command:** `{rerun_command}`",
        "",
        "## Per-Model Breakdown & Overall Totals",
        "",
        "| Provider | Model | Calls | Input Tokens | Output Tokens | Thought Tokens | Cached Tokens | Total Tokens | Avg Tokens / Req | Est. Total Cost (USD) | Est. Cost / Req (USD) |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]

    for (prov, mod), v in sorted(by_model.items()):
        lines.append(
            f"| {prov} | `{mod}` | {v['calls']} | {v['input_tokens']:,} | {v['output_tokens']:,} | "
            f"{v['thought_tokens']:,} | {v['cached_tokens']:,} | {v['total_tokens']:,} | "
            f"{v['total_tokens'] / denom:,.1f} | ${v['cost_usd']:.4f} | ${v['cost_usd'] / denom:.6f} |"
        )

    lines.append(
        f"| **TOTAL** | **All Models** | **{tot_calls}** | **{tot_in:,}** | **{tot_out:,}** | "
        f"**{tot_th:,}** | **{tot_ca:,}** | **{tot_tok:,}** | "
        f"**{tot_tok / denom:,.1f}** | **${tot_cost:.4f}** | **${tot_cost / denom:.6f}** |"
    )

    if by_phase:
        lines.extend(
            [
                "",
                "## Generation vs. Evaluation Breakdown",
                "",
                "| Phase | Calls | Total Tokens | Est. Cost (USD) |",
                "|---|---:|---:|---:|",
            ]
        )
        for phase, v in sorted(by_phase.items()):
            lines.append(
                f"| {phase} | {v['calls']} | {v['total_tokens']:,} | ${v['cost_usd']:.4f} |"
            )

    lines.extend(
        [
            "",
            "## Pricing Assumptions (USD per 1M Tokens)",
            "",
            "| Model | Input ($ / 1M) | Output ($ / 1M) |",
            "|---|---:|---:|",
        ]
    )
    for mod, (inp, outp) in sorted(MODEL_PRICING_PER_1M.items()):
        lines.append(f"| `{mod}` | ${inp:.2f} | ${outp:.2f} |")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def run_evaluation(
    input_csv: Path | str,
    output_csv: Path | str,
    dataset_dir: Path | str = "dataset",
    trace_dir: Optional[Path | str] = "code/traces",
    evaluation_md: Path | str = "code/evaluation/evaluation.md",
    usage_report_md: Path | str = "code/evaluation/usage_report.md",
    case_ids: Optional[set[str]] = None,
    llm_review: bool = False,
    model: str = DEFAULT_MODEL,
    run_id: Optional[str] = None,
) -> list[CaseVerdict]:
    """Run independent evaluation over output_csv and write evaluation.md and usage_report.md."""
    requests = load_requests(input_csv)
    if case_ids is not None:
        requests = [r for r in requests if r.case_id in case_ids]

    header_errors: list[str] = []
    rows_by_id: dict[str, dict[str, str]] = {}
    with open(output_csv, mode="r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        if list(reader.fieldnames or []) != OUTPUT_COLUMNS:
            header_errors.append(
                f"Header mismatch: got {reader.fieldnames}, expected {OUTPUT_COLUMNS}"
            )
        for row in reader:
            cid = (row.get("case_id") or "").strip()
            if cid in rows_by_id:
                header_errors.append(f"Duplicate case_id in output CSV: {cid}")
            rows_by_id[cid] = row

    t_dir = Path(trace_dir) if trace_dir else None
    eval_usage_path = (t_dir / "eval_usage.jsonl") if t_dir else None
    eval_tracker = UsageTracker(log_path=eval_usage_path)
    auditor = (
        IndependentLLMAuditor(
            model=model,
            usage_tracker=eval_tracker,
            creative_inspector=CreativeInspector(
                dataset_dir=dataset_dir,
                cache_path=(t_dir / "media_cache.json") if t_dir else None,
            ),
        )
        if llm_review
        else None
    )

    verdicts: list[CaseVerdict] = []
    with DatasetStore(dataset_dir=dataset_dir) as store:
        for req in requests:
            row = rows_by_id.get(req.case_id)
            if row is None:
                verdicts.append(
                    CaseVerdict(
                        case_id=req.case_id,
                        verdict="FAIL",
                        evidence_ok=False,
                        reasoning_ok=False,
                        decision_ok=False,
                        failures=[f"Missing row for {req.case_id} in {output_csv}"],
                    )
                )
                continue

            verdict, evidence, _ = evaluate_case_deterministic(req, row, store, trace_dir=t_dir)
            if auditor is not None and verdict.verdict != "FAIL":
                llm_v, note = auditor.audit_case(evidence, row, store)
                verdict.llm_review_note = note
                if llm_v == "FAIL":
                    verdict.verdict = "FAIL"
                    verdict.reasoning_ok = False
                    verdict.failures.append(f"LLM Audit FAIL: {note}")
                elif llm_v == "NEEDS_REVIEW" and verdict.verdict == "PASS":
                    verdict.verdict = "NEEDS_REVIEW"
            verdicts.append(verdict)

    write_evaluation_md(
        verdicts=verdicts,
        output_path=Path(evaluation_md),
        input_csv=str(input_csv),
        evaluated_csv=str(output_csv),
        header_errors=header_errors,
    )

    usage_files: list[Path] = []
    if t_dir is not None:
        usage_files.append(t_dir / "usage.jsonl")
        if eval_usage_path is not None and eval_usage_path.exists():
            usage_files.append(eval_usage_path)

    write_usage_report_md(
        usage_jsonl_paths=usage_files,
        output_path=Path(usage_report_md),
        num_requests=len(requests),
        rerun_command=(
            f"python code/main.py --input {input_csv} --output {output_csv} "
            f"--trace-dir {trace_dir or 'code/traces'} --workers 3 --resume"
        ),
        run_id=run_id,
        trace_dir=t_dir,
    )
    return verdicts


def main() -> None:
    parser = argparse.ArgumentParser(description="Independent Evaluator for Advertising Allocation Agent")
    parser.add_argument("--input", default="dataset/marketing_requests.csv")
    parser.add_argument("--output-csv", default="output.csv")
    parser.add_argument("--dataset-dir", default="dataset")
    parser.add_argument("--trace-dir", default="code/traces")
    parser.add_argument("--evaluation-md", default="code/evaluation/evaluation.md")
    parser.add_argument("--usage-report-md", default="code/evaluation/usage_report.md")
    parser.add_argument("--cases", default=None)
    parser.add_argument("--llm-review", action="store_true", help="Enable independent Gemini qualitative audit.")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--run-id", default=None, help="Optional run_id filter for usage_report.md")
    args = parser.parse_args()

    selected = (
        {c.strip() for c in args.cases.split(",") if c.strip()}
        if args.cases
        else None
    )
    verdicts = run_evaluation(
        input_csv=args.input,
        output_csv=args.output_csv,
        dataset_dir=args.dataset_dir,
        trace_dir=args.trace_dir,
        evaluation_md=args.evaluation_md,
        usage_report_md=args.usage_report_md,
        case_ids=selected,
        llm_review=args.llm_review,
        model=args.model,
        run_id=args.run_id,
    )
    pass_n = sum(1 for v in verdicts if v.verdict == "PASS")
    rev_n = sum(1 for v in verdicts if v.verdict == "NEEDS_REVIEW")
    fail_n = sum(1 for v in verdicts if v.verdict == "FAIL")
    print(f"Evaluated {len(verdicts)} cases -> PASS={pass_n}, NEEDS_REVIEW={rev_n}, FAIL={fail_n}")
    print(f"Reports: {args.evaluation_md}, {args.usage_report_md}")


if __name__ == "__main__":
    main()
