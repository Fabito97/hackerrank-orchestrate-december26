"""Strict CSV/JSON contract validator and serializer (UTF-8, LF)."""

from __future__ import annotations

import csv
import json
from decimal import Decimal
from pathlib import Path
from typing import Any

from models import MarketingRequest, PlanResult

OUTPUT_COLUMNS = [
    "case_id",
    "allocations_json",
    "unallocated_budget_usd",
    "decision_metrics_json",
    "creative_recommendations_json",
    "comparisons_json",
    "evidence_refs_json",
    "rationale",
]


def _num(val: Decimal) -> int | float:
    if val == val.to_integral_value():
        return int(val)
    return float(val.quantize(Decimal("0.01")))


def _compact_json(obj: list[Any]) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def plan_to_row(plan: PlanResult, request: MarketingRequest) -> dict[str, Any]:
    """Validate a PlanResult against the request and convert to a CSV row dict."""
    total_alloc = sum((a.allocation_usd for a in plan.allocations), Decimal("0"))
    expected_unalloc = request.budget_usd - total_alloc
    if plan.unallocated_budget_usd != expected_unalloc:
        raise ValueError(
            f"{plan.case_id}: unallocated_budget_usd ({plan.unallocated_budget_usd}) "
            f"!= budget ({request.budget_usd}) - allocations ({total_alloc})"
        )
    if plan.unallocated_budget_usd < Decimal("0"):
        raise ValueError(f"{plan.case_id}: negative unallocated_budget_usd ({plan.unallocated_budget_usd})")

    alloc_dicts = [
        {
            "ad_variant_id": a.ad_variant_id,
            "scope": a.scope,
            "allocation_usd": _num(a.allocation_usd),
        }
        for a in plan.allocations
    ]
    ref_dicts = [{"source_id": r.source_id, "detail": r.detail} for r in plan.evidence_refs]

    return {
        "case_id": plan.case_id,
        "allocations_json": _compact_json(alloc_dicts),
        "unallocated_budget_usd": _num(plan.unallocated_budget_usd),
        "decision_metrics_json": _compact_json(plan.decision_metrics),
        "creative_recommendations_json": _compact_json(plan.creative_recommendations),
        "comparisons_json": _compact_json(plan.comparisons),
        "evidence_refs_json": _compact_json(ref_dicts),
        "rationale": " ".join(plan.rationale.split()),
    }


def write_output_csv(
    plans: list[tuple[MarketingRequest, PlanResult]],
    output_path: Path | str,
) -> None:
    """Write validated plans to CSV with UTF-8 encoding and LF line endings."""
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    seen: set[str] = set()
    rows: list[dict[str, Any]] = []
    for req, plan in plans:
        if plan.case_id in seen:
            raise ValueError(f"Duplicate case_id in output: {plan.case_id}")
        seen.add(plan.case_id)
        rows.append(plan_to_row(plan, req))

    with open(out, mode="w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=OUTPUT_COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
