"""Per-case trace persistence for auditability and evaluator verification."""

from __future__ import annotations

import json
from pathlib import Path

from models import Candidate, CaseEvidence, DeliveryAssessment, PlanResult


def write_case_trace(
    trace_dir: Path | str,
    evidence: CaseEvidence,
    assessments: list[DeliveryAssessment],
    candidates: list[Candidate],
    plan: PlanResult,
) -> Path:
    """Write a structured JSON trace for a single case, including post-cutoff exclusions."""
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
