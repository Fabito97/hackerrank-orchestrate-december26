"""Deterministic budget allocation engine (Phase 1 baseline)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from measurement.reconciler import round_display
from models import (
    AllocationItem,
    Candidate,
    CaseEvidence,
    EvidenceRef,
    PlanResult,
)


def _rank_key(candidate: Candidate, objective: str) -> tuple[Any, ...]:
    assert candidate.primary_value is not None
    if objective == "cost_per_outcome":
        return (
            candidate.primary_value,
            candidate.total_spend_usd,
            candidate.ad_id,
            candidate.scope_id,
        )
    # max_confirmed_outcomes or net_value -> maximize primary_value
    return (
        -candidate.primary_value,
        candidate.total_spend_usd,
        candidate.ad_id,
        candidate.scope_id,
    )


def _format_num(val: Decimal) -> int | float:
    """Return int if whole number, else float rounded to 2 decimals."""
    if val == val.to_integral_value():
        return int(val)
    return float(val.quantize(Decimal("0.01")))


def build_plan(evidence: CaseEvidence, candidates: list[Candidate]) -> PlanResult:
    """Compute optimal deterministic allocations under scope/ad caps and budget."""
    req = evidence.request
    scope_map = {s.scope_id: s for s in evidence.scopes}

    # Track remaining spend room per scope (None means uncapped at scope level)
    scope_remaining: dict[str, Decimal | None] = {
        s.scope_id: s.max_spend_usd for s in evidence.scopes
    }
    remaining_budget = req.budget_usd

    fundable = [c for c in candidates if c.fundable]
    if req.objective == "net_value":
        fundable = [c for c in fundable if c.primary_value is not None and c.primary_value > 0]

    ranked = sorted(fundable, key=lambda c: _rank_key(c, req.objective))

    allocations: list[AllocationItem] = []
    for cand in ranked:
        if remaining_budget <= Decimal("0"):
            break

        limits: list[Decimal] = [remaining_budget]
        sc_rem = scope_remaining.get(cand.scope_id)
        if sc_rem is not None:
            limits.append(sc_rem)
        if cand.ad_limit_max_spend_usd is not None:
            limits.append(cand.ad_limit_max_spend_usd)

        alloc = min(limits)
        if alloc <= Decimal("0"):
            continue

        allocations.append(
            AllocationItem(
                ad_variant_id=cand.ad_id,
                scope={"scope_id": cand.scope_id},
                allocation_usd=alloc,
            )
        )
        remaining_budget -= alloc
        if sc_rem is not None:
            scope_remaining[cand.scope_id] = sc_rem - alloc

    total_allocated = sum((a.allocation_usd for a in allocations), Decimal("0"))
    unallocated = req.budget_usd - total_allocated

    # Build decision_metrics_json for client candidates in eligible scopes (or any funded candidate)
    funded_pairs = {(a.ad_variant_id, a.scope["scope_id"]) for a in allocations}
    decision_metrics: list[dict[str, Any]] = []
    for cand in candidates:
        if cand.ad_source != "campaign":
            continue
        if not cand.scope_eligible and (cand.ad_id, cand.scope_id) not in funded_pairs:
            continue
        decision_metrics.append(
            {
                "ad_variant_id": cand.ad_id,
                "scope": {"scope_id": cand.scope_id},
                "primary": {
                    "name": cand.primary_metric_name,
                    "value": round_display(cand.primary_value, 2),
                    "unit": cand.primary_unit,
                    "status": cand.primary_status,
                },
                "secondary": {
                    "name": cand.secondary_metric_name,
                    "value": round_display(cand.secondary_value_pct, 2),
                    "unit": "percent",
                    "status": cand.secondary_status,
                    "operator": cand.secondary_operator,
                    "limit": _format_num(cand.secondary_limit_pct),
                    "meets_limit": cand.meets_secondary_limit,
                },
            }
        )

    # Build grounded evidence_refs_json from source IDs used
    evidence_refs: list[EvidenceRef] = [
        EvidenceRef(
            source_id=req.case_id,
            detail=(
                f"Budget ${_format_num(req.budget_usd)}, objective {req.objective}, "
                f"as_of {req.as_of.isoformat()}, secondary {req.secondary_metric} "
                f"{req.secondary_operator} {_format_num(req.secondary_limit_pct)}%."
            ),
        )
    ]
    seen_refs: set[str] = {req.case_id}

    for cand in candidates:
        if cand.ad_source != "campaign" or not cand.scope_eligible:
            continue
        if cand.scope_id not in seen_refs:
            sc = scope_map[cand.scope_id]
            cap_str = f"spend cap ${_format_num(sc.max_spend_usd)}" if sc.max_spend_usd is not None else "no scope cap"
            evidence_refs.append(
                EvidenceRef(
                    source_id=cand.scope_id,
                    detail=f"Eligible scope ({sc.region or sc.country or 'market'}), {cap_str}.",
                )
            )
            seen_refs.add(cand.scope_id)
        for lid in cand.ad_limit_ids:
            if lid not in seen_refs:
                evidence_refs.append(
                    EvidenceRef(
                        source_id=lid,
                        detail=f"Ad limit for {cand.ad_id} in {cand.scope_id}: max spend ${cand.ad_limit_max_spend_usd}.",
                    )
                )
                seen_refs.add(lid)
        for a in cand.assessments:
            if a.primary_report_id and a.primary_report_id not in seen_refs:
                evidence_refs.append(
                    EvidenceRef(
                        source_id=a.primary_report_id,
                        detail=(
                            f"{cand.ad_id}/{cand.scope_id} ({a.delivery_id}): "
                            f"qualifying_outcomes={a.qualifying_outcomes} ({a.primary_status})."
                        ),
                    )
                )
                seen_refs.add(a.primary_report_id)
            if a.secondary_report_id and a.secondary_report_id not in seen_refs:
                if a.secondary_status == "confirmed":
                    sec_desc = f"{a.secondary_numerator}/{a.secondary_denominator} ({round_display(a.secondary_rate_pct, 2)}%)"
                else:
                    sec_desc = f"{a.secondary_status} (settles_on={a.secondary_settles_on})"
                evidence_refs.append(
                    EvidenceRef(
                        source_id=a.secondary_report_id,
                        detail=f"{cand.ad_id}/{cand.scope_id} secondary {req.secondary_metric}: {sec_desc}.",
                    )
                )
                seen_refs.add(a.secondary_report_id)

    # Concise deterministic rationale (Phase 3 adds LLM narrative)
    if allocations:
        alloc_summary = ", ".join(
            f"{a.ad_variant_id} in {a.scope['scope_id']} (${_format_num(a.allocation_usd)})"
            for a in allocations
        )
        rationale = (
            f"Allocated ${_format_num(total_allocated)} of ${_format_num(req.budget_usd)} "
            f"under {req.objective} and {req.secondary_metric} {req.secondary_operator} "
            f"{_format_num(req.secondary_limit_pct)}%: {alloc_summary}. "
            f"Left ${_format_num(unallocated)} unallocated."
        )
    else:
        rationale = (
            f"No eligible placements met confirmed evidence and {req.secondary_metric} "
            f"{req.secondary_operator} {_format_num(req.secondary_limit_pct)}% by {req.as_of.isoformat()}; "
            f"left full ${_format_num(unallocated)} unallocated."
        )

    return PlanResult(
        case_id=req.case_id,
        allocations=allocations,
        unallocated_budget_usd=unallocated,
        decision_metrics=decision_metrics,
        creative_recommendations=[],
        comparisons=[],
        evidence_refs=evidence_refs,
        rationale=rationale,
    )
