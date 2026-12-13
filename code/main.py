"""Callable recommendation API and batch CLI runner."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Optional

# Ensure code/ is importable whether invoked as `python code/main.py` or `python -m code.main`
CODE_DIR = Path(__file__).resolve().parent
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

from allocation import build_plan
from evidence import DatasetStore, load_requests
from measurement import reconcile_case
from models import MarketingRequest, PlanResult
from traces import write_case_trace
from writer import write_output_csv


def recommend_case(
    request: MarketingRequest,
    store: DatasetStore,
    trace_dir: Optional[Path | str] = None,
) -> PlanResult:
    """Single-case recommendation API shared by sample tests and scored runs."""
    evidence = store.fetch_case_evidence(request)
    assessments, candidates = reconcile_case(evidence)
    plan = build_plan(evidence, candidates)
    if trace_dir is not None:
        write_case_trace(trace_dir, evidence, assessments, candidates, plan)
    return plan


def run_batch(
    input_csv: Path | str,
    output_csv: Path | str,
    dataset_dir: Path | str = "dataset",
    trace_dir: Optional[Path | str] = "code/traces",
    case_ids: Optional[set[str]] = None,
) -> list[tuple[MarketingRequest, PlanResult]]:
    """Run the recommendation API over a CSV of requests and write output_csv."""
    requests = load_requests(input_csv)
    if case_ids is not None:
        requests = [r for r in requests if r.case_id in case_ids]

    results: list[tuple[MarketingRequest, PlanResult]] = []
    with DatasetStore(dataset_dir=dataset_dir) as store:
        for req in requests:
            plan = recommend_case(req, store, trace_dir=trace_dir)
            results.append((req, plan))

    write_output_csv(results, output_csv)
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description="Advertising Allocation Agent CLI")
    parser.add_argument(
        "--input",
        default="dataset/marketing_requests.csv",
        help="Path to input marketing requests CSV",
    )
    parser.add_argument(
        "--output",
        default="output.csv",
        help="Path to write output CSV",
    )
    parser.add_argument(
        "--dataset-dir",
        default="dataset",
        help="Path to read-only dataset directory",
    )
    parser.add_argument(
        "--trace-dir",
        default="code/traces",
        help="Directory to write per-case JSON traces",
    )
    parser.add_argument(
        "--cases",
        default=None,
        help="Optional comma-separated list of case_ids to run (e.g. case_01,case_02)",
    )
    args = parser.parse_args()

    selected = (
        {c.strip() for c in args.cases.split(",") if c.strip()}
        if args.cases
        else None
    )
    results = run_batch(
        input_csv=args.input,
        output_csv=args.output,
        dataset_dir=args.dataset_dir,
        trace_dir=args.trace_dir,
        case_ids=selected,
    )
    print(f"Generated {len(results)} plans -> {args.output}")


if __name__ == "__main__":
    main()
