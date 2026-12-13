"""Per-case trace persistence and fingerprinted checkpoint loading."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Optional

from models import (
    AllocationConstraints,
    Candidate,
    CaseEvidence,
    DeliveryAssessment,
    MarketingRequest,
    PlanResult,
    ToolCallTrace,
)

PIPELINE_VERSION = "v2-audit-hardened"


def compute_input_fingerprint(
    request: MarketingRequest,
    brief_text: Optional[str],
    model: str,
    use_llm: bool,
    prompt_hash: str = "",
) -> str:
    """Compute a deterministic SHA-256 fingerprint for safe --resume verification."""
    payload = {
        "pipeline_version": PIPELINE_VERSION,
        "use_llm": use_llm,
        "model": model if use_llm else "deterministic",
        "prompt_hash": prompt_hash,
        "request": request.model_dump(mode="json"),
        "brief_sha256": hashlib.sha256((brief_text or "").encode("utf-8")).hexdigest()[:16],
    }
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:24]


def write_case_trace(
    trace_dir: Path | str,
    evidence: CaseEvidence,
    assessments: list[DeliveryAssessment],
    candidates: list[Candidate],
    plan: PlanResult,
    tool_calls: Optional[list[ToolCallTrace]] = None,
    constraints: Optional[AllocationConstraints] = None,
    input_fingerprint: Optional[str] = None,
    run_id: str = "default",
) -> Path:
    """Write a structured JSON trace for a single case, including fingerprint, run_id, and exclusions."""
    out_dir = Path(trace_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    trace_path = out_dir / f"{evidence.request.case_id}.json"

    payload = {
        "run_id": run_id,
        "pipeline_version": PIPELINE_VERSION,
        "input_fingerprint": input_fingerprint,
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


def load_plan_from_trace(
    trace_dir: Path | str,
    case_id: str,
    expected_fingerprint: Optional[str] = None,
    expected_request: Optional[MarketingRequest] = None,
    allow_legacy: bool = False,
) -> Optional[PlanResult]:
    """Reload a previously completed PlanResult only if request and fingerprint match."""
    trace_path = Path(trace_dir) / f"{case_id}.json"
    if not trace_path.exists():
        return None
    try:
        data = json.loads(trace_path.read_text(encoding="utf-8"))
        plan_data = data.get("plan")
        if not isinstance(plan_data, dict):
            return None

        # Always verify core request fields match if expected_request is provided
        if expected_request is not None:
            saved_req = data.get("request") or {}
            if (
                saved_req.get("case_id") != expected_request.case_id
                or saved_req.get("as_of") != expected_request.as_of.isoformat()
                or str(saved_req.get("budget_usd")) != str(expected_request.budget_usd)
                or saved_req.get("objective") != expected_request.objective
                or saved_req.get("campaign_id") != expected_request.campaign_id
            ):
                return None

        saved_fp = data.get("input_fingerprint")
        if expected_fingerprint is not None:
            if saved_fp is None:
                if not allow_legacy:
                    return None
            elif saved_fp != expected_fingerprint:
                return None

        return PlanResult.model_validate(plan_data)
    except Exception:  # noqa: BLE001
        return None
