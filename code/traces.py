"""Per-case trace persistence for auditability and evaluator verification."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

from models import (
    AllocationConstraints,
    Candidate,
    CaseEvidence,
    DeliveryAssessment,
    PlanResult,
    ToolCallTrace,
)


def write_case_trace(
    trace_dir: Path | str,
    evidence: CaseEvidence,
    assessments: list[DeliveryAssessment],
    candidates: list[Candidate],
    plan: PlanResult,
    tool_calls: Optional[list[ToolCallTrace]] = None,
    constraints: Optional[AllocationConstraints] = None,
) -> Path:
    """Write a structured JSON trace for a single case, including post-cutoff exclusions and agent tool calls."""
    out_dir = Path(trace_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    trace_path = out_dir / f"{evidence.request.case_id}.json"

    payload = {
        "request": evidence.request.model_dump(mode="json"),
        "brief_path": evidence.brief_path,
        "retrieved_counts": {
            "scopes": len(evidence.scopes),
            "deliveries": len(evidence.deliveries),
            "ads": len(evidence.ads),
            "ad_limits": len(evidence.ad_limits),
            "outcome_reports": len(evidence.outcome_reports),
            "secondary_reports": len(evidence.secondary_reports),
            "ab_tests": len(evidence.ab_tests),
            "video_segments": len(evidence.video_segments),
        },
        "excluded_records": [e.model_dump(mode="json") for e in evidence.excluded_records],
        "applied_constraints": constraints.model_dump(mode="json") if constraints else {},
        "tool_calls": [t.model_dump(mode="json") for t in (tool_calls or [])],
        "delivery_assessments": [a.model_dump(mode="json") for a in assessments],
        "candidates": [
            c.model_dump(mode="json", exclude={"assessments"}) for c in candidates
        ],
        "plan": plan.model_dump(mode="json"),
    }

    trace_path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return trace_path


def load_plan_from_trace(trace_dir: Path | str, case_id: str) -> Optional[PlanResult]:
    """Reload a previously completed PlanResult from code/traces/<case_id>.json if valid."""
    trace_path = Path(trace_dir) / f"{case_id}.json"
    if not trace_path.exists():
        return None
    try:
        data = json.loads(trace_path.read_text(encoding="utf-8"))
        plan_data = data.get("plan")
        if not isinstance(plan_data, dict):
            return None
        return PlanResult.model_validate(plan_data)
    except Exception:  # noqa: BLE001
        return None
