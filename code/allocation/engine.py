"""Deterministic budget allocation engine (Phase 2: all objectives, shared caps, fixed menus)."""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
from typing import Any, Optional

from measurement.reconciler import round_display
from models import (
    AllocationConstraints,
    AllocationItem,
    Candidate,
    CaseEvidence,
    EvidenceRef,
    FixedPackageOption,
    PlanResult,
    SharedCapRule,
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
    if objective == "net_value":
        # Maximize net contribution per dollar of spend (case_12: $5.39/$ beats $4.70/$)
        efficiency = (
            candidate.net_value_per_dollar
            if candidate.net_value_per_dollar is not None
            else candidate.primary_value
        )
        return (
            -efficiency,
            -candidate.primary_value,
            candidate.total_spend_usd,
            candidate.ad_id,
            candidate.scope_id,
        )
    # max_confirmed_outcomes -> maximize confirmed outcomes
    return (
        -candidate.primary_value,
        candidate.total_spend_usd,
        candidate.ad_id,
        candidate.scope_id,
    )


def _format_num(val: Decimal) -> int | float:
    if val == val.to_integral_value():
        return int(val)
    return float(val.quantize(Decimal("0.01")))


def _matches_shared_cap(ad_id: str, scope_id: str, rule: SharedCapRule) -> bool:
    ad_ok = (not rule.ad_ids) or (ad_id in rule.ad_ids)
    sc_ok = (not rule.scope_ids) or (scope_id in rule.scope_ids)
    return ad_ok and sc_ok


def _solve_fixed_packages(
    evidence: CaseEvidence,
    candidates: list[Candidate],
    constraints: AllocationConstraints,
) -> tuple[list[AllocationItem], str]:
    """Exact enumeration over small indivisible fixed-package menus (e.g. case_293)."""
    req = evidence.request
    options = constraints.fixed_packages
    scope_map = {s.scope_id: s for s in evidence.scopes}
    ad_limit_by_pair: dict[tuple[str, str], Optional[Decimal]] = {
        (c.ad_id, c.scope_id): c.ad_limit_max_spend_usd for c in candidates
    }
    excluded_pairs = {
        (ex.ad_id, ex.scope_id) for ex in constraints.excluded_placements
    }

    best_score: Optional[tuple[Decimal, Decimal, str]] = None
    best_subset: list[FixedPackageOption] = []

    n = len(options)
    for mask in range(1 << n):
        subset = [options[i] for i in range(n) if (mask >> i) & 1]
        names = {opt.option_name for opt in subset}

        # Check pairwise conflicts
        conflict = False
        for opt in subset:
            if any(c in names for c in opt.conflicts_with):
                conflict = True
                break
        if conflict:
            continue

        # Aggregate spend per scope, per (ad, scope), per shared cap, and total
        total_spend = Decimal("0")
        spend_by_scope: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))
        spend_by_pair: dict[tuple[str, str], Decimal] = defaultdict(lambda: Decimal("0"))
        total_outcomes = Decimal("0")
        total_sec_num = Decimal("0")
        total_sec_den = Decimal("0")
        valid = True

        for opt in subset:
            for leg in opt.legs:
                sc = scope_map.get(leg.scope_id)
                if sc is None or not sc.eligible:
                    valid = False
                    break
                if (leg.ad_id, leg.scope_id) in excluded_pairs or (leg.ad_id, None) in excluded_pairs:
                    valid = False
                    break
                total_spend += leg.spend_usd
                spend_by_scope[leg.scope_id] += leg.spend_usd
                spend_by_pair[(leg.ad_id, leg.scope_id)] += leg.spend_usd
                total_outcomes += leg.expected_outcomes
                total_sec_num += leg.expected_sec_numerator
                total_sec_den += leg.expected_sec_denominator
            if not valid:
                break

        if not valid or total_spend > req.budget_usd:
            continue

        # Check scope caps and ad limits
        for sc_id, sp in spend_by_scope.items():
            sc_cap = scope_map[sc_id].max_spend_usd
            if sc_cap is not None and sp > sc_cap:
                valid = False
                break
        if not valid:
            continue

        for pair, sp in spend_by_pair.items():
            ad_cap = ad_limit_by_pair.get(pair)
            if ad_cap is not None and sp > ad_cap:
                valid = False
                break
        if not valid:
            continue

        # Check shared caps
        for rule in constraints.shared_caps:
            shared_spend = sum(
                (sp for (aid, sid), sp in spend_by_pair.items() if _matches_shared_cap(aid, sid, rule)),
                Decimal("0"),
            )
            if shared_spend > rule.max_spend_usd:
                valid = False
                break
        if not valid:
            continue

        # Check combined account-wide secondary limit if any spend is allocated
        if subset and total_sec_den > Decimal("0"):
            combined_rate = (Decimal(100) * total_sec_num) / total_sec_den
            if req.secondary_operator == "<=" and combined_rate > req.secondary_limit_pct:
                continue
            if req.secondary_operator == ">=" and combined_rate < req.secondary_limit_pct:
                continue

        # Score the feasible subset (higher tuple wins)
        if req.objective == "max_confirmed_outcomes":
            primary_score = total_outcomes
        elif req.objective == "net_value":
            # Compute net value across legs
            nv = Decimal("0")
            for opt in subset:
                for leg in opt.legs:
                    if leg.ad_id in constraints.ad_contribution_overrides:
                        unit_c = constraints.ad_contribution_overrides[leg.ad_id]
                    else:
                        unit_c = (req.outcome_value_usd or Decimal("0")) - (
                            req.incentive_cost_usd or Decimal("0")
                        )
                    nv += unit_c * leg.expected_outcomes - leg.spend_usd
            primary_score = nv
        else:
            # cost_per_outcome -> minimize cost (maximize negative cost); empty set is 0
            primary_score = (
                -(total_spend / total_outcomes) if total_outcomes > 0 else Decimal("-999999")
            )

        label = ",".join(sorted(names))
        score_tuple = (primary_score, -total_spend, label)
        if best_score is None or score_tuple > best_score:
            best_score = score_tuple
            best_subset = subset

    allocs_by_pair: dict[tuple[str, str], Decimal] = defaultdict(lambda: Decimal("0"))
    for opt in best_subset:
        for leg in opt.legs:
            allocs_by_pair[(leg.ad_id, leg.scope_id)] += leg.spend_usd

    allocations = [
        AllocationItem(
            ad_variant_id=aid,
            scope={"scope_id": sid},
            allocation_usd=amt,
        )
        for (aid, sid), amt in sorted(allocs_by_pair.items())
        if amt > Decimal("0")
    ]
    chosen_names = ", ".join(o.option_name for o in best_subset) or "no package"
    return allocations, f"Selected fixed package option(s): {chosen_names}."


def build_plan(
    evidence: CaseEvidence,
    candidates: list[Candidate],
    constraints: Optional[AllocationConstraints] = None,
) -> PlanResult:
    """Compute optimal deterministic allocations under scope, ad, shared, and package constraints."""
    req = evidence.request
    constraints = constraints or AllocationConstraints()
    scope_map = {s.scope_id: s for s in evidence.scopes}

    extra_rationale_note = ""
    if constraints.fixed_packages:
        allocations, extra_rationale_note = _solve_fixed_packages(evidence, candidates, constraints)
    else:
        scope_remaining: dict[str, Decimal | None] = {
            s.scope_id: s.max_spend_usd for s in evidence.scopes
        }
        shared_remaining: list[Decimal] = [r.max_spend_usd for r in constraints.shared_caps]
        remaining_budget = req.budget_usd

        fundable = [c for c in candidates if c.fundable]
        if req.objective == "net_value":
            fundable = [c for c in fundable if c.primary_value is not None and c.primary_value > 0]

        ranked = sorted(fundable, key=lambda c: _rank_key(c, req.objective))

        allocations = []
        for cand in ranked:
            if remaining_budget <= Decimal("0"):
                break

            limits: list[Decimal] = [remaining_budget]
            sc_rem = scope_remaining.get(cand.scope_id)
            if sc_rem is not None:
                limits.append(sc_rem)
            if cand.ad_limit_max_spend_usd is not None:
                limits.append(cand.ad_limit_max_spend_usd)

            matching_shared_idxs = [
                idx
                for idx, rule in enumerate(constraints.shared_caps)
                if _matches_shared_cap(cand.ad_id, cand.scope_id, rule)
            ]
            for idx in matching_shared_idxs:
                limits.append(shared_remaining[idx])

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
            for idx in matching_shared_idxs:
                shared_remaining[idx] -= alloc

            if constraints.max_single_block_only:
                break

    total_allocated = sum((a.allocation_usd for a in allocations), Decimal("0"))
    unallocated = req.budget_usd - total_allocated

    funded_pairs = {(a.ad_variant_id, a.scope["scope_id"]) for a in allocations}
    decision_metrics: list[dict[str, Any]] = []
    for cand in candidates:
        if cand.ad_source != "campaign":
            continue
        if not cand.scope_eligible and (cand.ad_id, cand.scope_id) not in funded_pairs:
            continue
        sec_block: dict[str, Any] = {
            "name": cand.secondary_metric_name,
            "value": round_display(cand.secondary_value_pct, 2),
            "unit": "percent",
            "status": cand.secondary_status,
            "operator": cand.secondary_operator,
            "limit": _format_num(cand.secondary_limit_pct),
            "meets_limit": cand.meets_secondary_limit,
        }
        if cand.secondary_best_case_pct is not None and cand.secondary_worst_case_pct is not None:
            sec_block["best_case_pct"] = round_display(cand.secondary_best_case_pct, 2)
            sec_block["worst_case_pct"] = round_display(cand.secondary_worst_case_pct, 2)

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
                "secondary": sec_block,
            }
        )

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
    if extra_rationale_note:
        rationale = f"{extra_rationale_note} {rationale}"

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
