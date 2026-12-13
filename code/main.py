"""Callable recommendation API and batch CLI runner."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import sys
from pathlib import Path
from typing import Optional

# Ensure code/ is importable whether invoked as `python code/main.py` or `python -m code.main`
CODE_DIR = Path(__file__).resolve().parent
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

from agent import AllocationAgent, DEFAULT_MODEL, UsageTracker
from allocation import build_plan
from creative import CreativeInspector
from evidence import DatasetStore, load_requests
from measurement import reconcile_case
from models import AllocationConstraints, MarketingRequest, PlanResult
from traces import write_case_trace
from writer import write_output_csv


def recommend_case(
    request: MarketingRequest,
    store: DatasetStore,
    trace_dir: Optional[Path | str] = None,
    agent: Optional[AllocationAgent] = None,
) -> PlanResult:
    """Single-case recommendation API shared by sample tests and scored runs."""
    evidence = store.fetch_case_evidence(request)
    if agent is not None:
        assessments, candidates, plan, tool_calls, constraints = agent.run_case(evidence, store)
    else:
        constraints = AllocationConstraints()
        assessments, candidates = reconcile_case(evidence, constraints)
        plan = build_plan(evidence, candidates, constraints)
        tool_calls = []

    if trace_dir is not None:
        write_case_trace(
            trace_dir,
            evidence,
            assessments,
            candidates,
            plan,
            tool_calls=tool_calls,
            constraints=constraints,
        )
    return plan


def run_batch(
    input_csv: Path | str,
    output_csv: Path | str,
    dataset_dir: Path | str = "dataset",
    trace_dir: Optional[Path | str] = "code/traces",
    case_ids: Optional[set[str]] = None,
    use_llm: bool = True,
    model: str = DEFAULT_MODEL,
    max_turns: int = 6,
    workers: int = 1,
) -> list[tuple[MarketingRequest, PlanResult]]:
    """Run the recommendation API over a CSV of requests and write output_csv."""
    requests = load_requests(input_csv)
    if case_ids is not None:
        requests = [r for r in requests if r.case_id in case_ids]

    usage_log = Path(trace_dir) / "usage.jsonl" if trace_dir is not None else None
    cache_path = Path(trace_dir) / "media_cache.json" if trace_dir is not None else None
    tracker = UsageTracker(log_path=usage_log)
    inspector = CreativeInspector(dataset_dir=dataset_dir, cache_path=cache_path)
    agent = (
        AllocationAgent(
            model=model,
            max_turns=max_turns,
            usage_tracker=tracker,
            creative_inspector=inspector,
        )
        if use_llm
        else None
    )

    if workers <= 1 or len(requests) <= 1:
        results: list[tuple[MarketingRequest, PlanResult]] = []
        with DatasetStore(dataset_dir=dataset_dir) as store:
            for req in requests:
                plan = recommend_case(req, store, trace_dir=trace_dir, agent=agent)
                results.append((req, plan))
    else:
        ordered_results: dict[str, tuple[MarketingRequest, PlanResult]] = {}

        def _process_one(req: MarketingRequest) -> tuple[MarketingRequest, PlanResult]:
            # Each worker thread opens its own read-only SQLite connections
            with DatasetStore(dataset_dir=dataset_dir) as local_store:
                plan = recommend_case(req, local_store, trace_dir=trace_dir, agent=agent)
                return (req, plan)

        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {pool.submit(_process_one, req): req.case_id for req in requests}
            for fut in as_completed(futures):
                req, plan = fut.result()
                ordered_results[req.case_id] = (req, plan)

        results = [ordered_results[r.case_id] for r in requests]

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
    parser.add_argument(
        "--no-llm",
        action="store_true",
        help="Run deterministic pipeline only (skip Gemini tool-calling agent).",
    )
    parser.add_argument(
        "--model",
        default=DEFAULT_MODEL,
        help=f"Gemini model to use (default: {DEFAULT_MODEL})",
    )
    parser.add_argument(
        "--max-turns",
        type=int,
        default=6,
        help="Max tool-calling turns per case (default: 6)",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=1,
        help="Number of concurrent worker threads for batch runs (default: 1)",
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
        use_llm=not args.no_llm,
        model=args.model,
        max_turns=args.max_turns,
        workers=args.workers,
    )
    print(f"Generated {len(results)} plans -> {args.output}")


if __name__ == "__main__":
    main()
