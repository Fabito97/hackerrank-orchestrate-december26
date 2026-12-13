"""Delivery-level measurement reconciliation and candidate pooling."""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Optional

from models import (
    AdLimitRecord,
    AllocationConstraints,
    BoundedAuditRule,
    Candidate,
    CaseEvidence,
    DeliveryAssessment,
    DeliveryRecord,
    ExtraSafetyCheck,
    MetricStatus,
    OutcomeReport,
    ScopeRecord,
    SecondaryReport,
)

NON_FINAL_PHRASES = (
    "reconciliation pending",
    "pending model checks",
    "still open",
)
REPLACEMENT_PHRASES = (
    "signed review replacing",
    "replacing the cumulative snapshot",
    "supersedes",
)


def _report_sort_key(report_id: str) -> tuple[int, str]:
    parts = report_id.rsplit("_", 1)
    if len(parts) == 2 and parts[1].isdigit():
        return (int(parts[1]), report_id)
    return (0, report_id)


def _is_non_final_definition(text: Optional[str]) -> bool:
    if not text:
        return False
    low = text.lower()
    return any(p in low for p in NON_FINAL_PHRASES)


def _is_replacement_definition(text: Optional[str]) -> bool:
    if not text:
        return False
    low = text.lower()
    return any(p in low for p in REPLACEMENT_PHRASES)


def _resolve_secondary_stream(
    secondaries: list[SecondaryReport],
    metric_name: str,
) -> tuple[
    Optional[int],
    Optional[int],
    Optional[Decimal],
    MetricStatus,
    Optional[str],
    Any,
    Optional[int],
    list[str],
]:
    matching = [s for s in secondaries if s.metric == metric_name]
    settled = [
        s
        for s in matching
        if s.numerator is not None
        and s.denominator is not None
        and s.denominator > 0
        and s.settles_on is None
    ]
    pending = [
        s for s in matching if s.numerator is None or s.settles_on is not None
    ]

    if settled:
        ordered = sorted(
            settled,
            key=lambda s: (s.reported_on, _report_sort_key(s.report_id)),
        )
        chosen = ordered[-1]
        superseded = [s.report_id for s in ordered[:-1]] + [s.report_id for s in pending]
        assert chosen.numerator is not None and chosen.denominator is not None
        rate = (Decimal(100) * Decimal(chosen.numerator)) / Decimal(chosen.denominator)
        return (
            chosen.numerator,
            chosen.denominator,
            rate,
            "confirmed",
            chosen.report_id,
            None,
            chosen.window_days,
            superseded,
        )
    if pending:
        ordered_p = sorted(
            pending,
            key=lambda s: (s.reported_on, _report_sort_key(s.report_id)),
        )
        chosen_p = ordered_p[-1]
        superseded = [s.report_id for s in ordered_p[:-1]]
        return (
            None,
            chosen_p.denominator,
            None,
            "pending",
            chosen_p.report_id,
            chosen_p.settles_on,
            chosen_p.window_days,
            superseded,
        )
    return (None, None, None, "unavailable", None, None, None, [])


def _reconcile_delivery(
    delivery: DeliveryRecord,
    outcomes: list[OutcomeReport],
    secondaries: list[SecondaryReport],
    success_event: str,
    secondary_metric: str,
    extra_checks: list[ExtraSafetyCheck],
) -> DeliveryAssessment:
    notes: list[str] = []

    # --- 1. Outcome reports (resolved independently of secondary reports) ---
    matching_outcomes = [
        o for o in outcomes if o.event == success_event and o.stage == "outcome"
    ]
    settled_outcomes = [
        o for o in matching_outcomes if o.count is not None and o.settles_on is None
    ]
    pending_outcomes = [
        o for o in matching_outcomes if o.count is None or o.settles_on is not None
    ]

    qualifying_outcomes: Optional[int] = None
    primary_status: MetricStatus = "unavailable"
    primary_report_id: Optional[str] = None
    primary_settles_on = None
    superseded_outcome_ids: list[str] = []

    if settled_outcomes:
        ordered = sorted(
            settled_outcomes,
            key=lambda o: (
                1 if _is_replacement_definition(o.measurement_definition) else 0,
                o.reported_on,
                _report_sort_key(o.report_id),
            ),
        )
        chosen = ordered[-1]
        superseded_outcome_ids = [o.report_id for o in ordered[:-1]] + [
            o.report_id for o in pending_outcomes
        ]
        primary_report_id = chosen.report_id
        if _is_non_final_definition(chosen.measurement_definition):
            primary_status = "pending"
            qualifying_outcomes = None
            notes.append(
                f"Outcome report {chosen.report_id} has non-final definition: {chosen.measurement_definition}"
            )
        else:
            primary_status = "confirmed"
            qualifying_outcomes = chosen.count
    elif pending_outcomes:
        ordered_p = sorted(
            pending_outcomes,
            key=lambda o: (o.reported_on, _report_sort_key(o.report_id)),
        )
        chosen_p = ordered_p[-1]
        primary_status = "pending"
        primary_report_id = chosen_p.report_id
        primary_settles_on = chosen_p.settles_on
        superseded_outcome_ids = [o.report_id for o in ordered_p[:-1]]
        notes.append(
            f"Outcome report {chosen_p.report_id} pending (settles_on={chosen_p.settles_on})"
        )
    else:
        notes.append(f"No outcome report for event '{success_event}' by cutoff")

    # --- 2. Primary secondary_metric stream ---
    (
        sec_num,
        sec_den,
        sec_rate,
        sec_status,
        sec_report_id,
        sec_settles_on,
        sec_window_days,
        superseded_sec_ids,
    ) = _resolve_secondary_stream(secondaries, secondary_metric)
    if sec_status == "pending":
        notes.append(f"Secondary report {sec_report_id} pending (settles_on={sec_settles_on})")
    elif sec_status == "unavailable":
        notes.append(f"No secondary report for metric '{secondary_metric}' by cutoff")

    # --- 3. Any extra safety-check secondary metrics (e.g. case_429 live_mode_misrouting_rate) ---
    extra_secondary_results: dict[str, dict[str, Any]] = {}
    for chk in extra_checks:
        e_num, e_den, e_rate, e_status, e_rid, e_settles, _, _ = _resolve_secondary_stream(
            secondaries, chk.metric
        )
        passed: Optional[bool] = None
        if e_status == "confirmed" and e_rate is not None and e_num is not None:
            if chk.require_zero_count:
                passed = e_num == 0
            elif chk.operator == "<=":
                passed = e_rate <= chk.limit_pct
            elif chk.operator == ">=":
                passed = e_rate >= chk.limit_pct
        extra_secondary_results[chk.metric] = {
            "report_id": e_rid,
            "numerator": e_num,
            "denominator": e_den,
            "rate_pct": str(e_rate) if e_rate is not None else None,
            "status": e_status,
            "settles_on": str(e_settles) if e_settles else None,
            "passed": passed,
        }

    return DeliveryAssessment(
        delivery_id=delivery.delivery_id,
        ad_id=delivery.ad_id,
        scope_id=delivery.scope_id,
        delivery_date=delivery.delivery_date,
        spend_usd=delivery.spend_usd,
        qualifying_outcomes=qualifying_outcomes,
        primary_status=primary_status,
        primary_report_id=primary_report_id,
        primary_settles_on=primary_settles_on,
        superseded_outcome_ids=superseded_outcome_ids,
        secondary_numerator=sec_num,
        secondary_denominator=sec_den,
        secondary_rate_pct=sec_rate,
        secondary_status=sec_status,
        secondary_report_id=sec_report_id,
        secondary_settles_on=sec_settles_on,
        secondary_window_days=sec_window_days,
        superseded_secondary_ids=superseded_sec_ids,
        extra_secondary_results=extra_secondary_results,
        notes=notes,
    )


def classify_ad_limits(
    limits: list[AdLimitRecord],
    operating_date,
) -> tuple[Optional[AdLimitRecord], list[AdLimitRecord], list[AdLimitRecord]]:
    """Separate governing active limit, superseded limits, and future-effective limits.

    Never falls back to a future-effective limit when no active limit applies.
    """
    if not limits:
        return None, [], []
    applicable = [
        lim
        for lim in limits
        if lim.effective_on is None or lim.effective_on <= operating_date
    ]
    future = [
        lim
        for lim in limits
        if lim.effective_on is not None and lim.effective_on > operating_date
    ]
    if not applicable:
        return None, [], sorted(
            future, key=lambda l: (l.effective_on or l.reported_on, _report_sort_key(l.limit_id))
        )
    ordered = sorted(
        applicable,
        key=lambda lim: (
            lim.effective_on or lim.reported_on,
            lim.reported_on,
            _report_sort_key(lim.limit_id),
        ),
    )
    return ordered[-1], ordered[:-1], sorted(
        future, key=lambda l: (l.effective_on or l.reported_on, _report_sort_key(l.limit_id))
    )


def _active_ad_limit(
    limits: list[AdLimitRecord],
    as_of_limit_date,
) -> tuple[Optional[Decimal], list[str], Optional[str], bool]:
    governing, superseded, future = classify_ad_limits(limits, as_of_limit_date)
    if governing is None:
        return None, [], None, bool(future)
    return (
        governing.max_spend_usd,
        [governing.limit_id],
        governing.limit_id,
        False,
    )


def _check_secondary_limit(
    rate_pct: Optional[Decimal],
    operator: str,
    limit_pct: Decimal,
    status: MetricStatus,
) -> Optional[bool]:
    if status != "confirmed" or rate_pct is None:
        return None
    if operator == "<=":
        return rate_pct <= limit_pct
    if operator == ">=":
        return rate_pct >= limit_pct
    return None


def _match_bounded_audit(
    ad_id: str,
    scope_id: str,
    delivery_ids: set[str],
    audits: list[BoundedAuditRule],
) -> Optional[BoundedAuditRule]:
    for rule in audits:
        if rule.delivery_id and rule.delivery_id in delivery_ids:
            return rule
        if rule.ad_id and rule.scope_id and rule.ad_id == ad_id and rule.scope_id == scope_id:
            return rule
        if rule.ad_id and not rule.scope_id and rule.ad_id == ad_id:
            return rule
        if rule.scope_id and not rule.ad_id and rule.scope_id == scope_id:
            return rule
    return None


def round_display(val: Optional[Decimal], places: int = 2) -> Optional[float]:
    if val is None:
        return None
    q = Decimal(10) ** (-places)
    return float(val.quantize(q, rounding=ROUND_HALF_UP))


def reconcile_case(
    evidence: CaseEvidence,
    constraints: Optional[AllocationConstraints] = None,
) -> tuple[list[DeliveryAssessment], list[Candidate]]:
    """Reconcile all deliveries in a case and pool them into (ad_id, scope_id) candidates."""
    req = evidence.request
    constraints = constraints or AllocationConstraints()
    scope_map: dict[str, ScopeRecord] = {s.scope_id: s for s in evidence.scopes}

    outcomes_by_delivery: dict[str, list[OutcomeReport]] = defaultdict(list)
    for o in evidence.outcome_reports:
        outcomes_by_delivery[o.delivery_id].append(o)

    sec_by_delivery: dict[str, list[SecondaryReport]] = defaultdict(list)
    for s in evidence.secondary_reports:
        sec_by_delivery[s.delivery_id].append(s)

    limits_by_pair: dict[tuple[str, str], list[AdLimitRecord]] = defaultdict(list)
    for lim in evidence.ad_limits:
        limits_by_pair[(lim.scope_id, lim.ad_id)].append(lim)

    assessments: list[DeliveryAssessment] = []
    by_candidate: dict[tuple[str, str], list[DeliveryAssessment]] = defaultdict(list)

    # --- Extra safety checks (ONLY metrics distinct from req.secondary_metric, e.g. case_429) ---
    effective_extra_checks = [
        chk for chk in constraints.extra_safety_checks if chk.metric != req.secondary_metric
    ]

    for d in evidence.deliveries:
        assessment = _reconcile_delivery(
            delivery=d,
            outcomes=outcomes_by_delivery.get(d.delivery_id, []),
            secondaries=sec_by_delivery.get(d.delivery_id, []),
            success_event=req.success_event,
            secondary_metric=req.secondary_metric,
            extra_checks=effective_extra_checks,
        )
        assessments.append(assessment)
        by_candidate[(d.ad_id, d.scope_id)].append(assessment)

    candidates: list[Candidate] = []
    for (ad_id, scope_id), group in by_candidate.items():
        scope = scope_map[scope_id]
        ad = evidence.ads.get(ad_id)
        ad_source = ad.ad_source if ad else "campaign"

        total_spend = sum((a.spend_usd for a in group), Decimal("0"))

        # --- Primary aggregation ---
        if all(a.primary_status == "confirmed" for a in group):
            total_outcomes = sum(a.qualifying_outcomes or 0 for a in group)
            primary_status: MetricStatus = "confirmed"
        elif any(a.primary_status == "pending" for a in group):
            total_outcomes = None
            primary_status = "pending"
        else:
            total_outcomes = None
            primary_status = "unavailable"

        primary_value: Optional[Decimal] = None
        net_value_per_dollar: Optional[Decimal] = None
        primary_unit = "USD"
        if req.objective == "cost_per_outcome":
            primary_unit = "USD"
            if primary_status == "confirmed" and total_outcomes is not None:
                if total_outcomes > 0:
                    primary_value = total_spend / Decimal(total_outcomes)
                else:
                    primary_value = None
        elif req.objective == "max_confirmed_outcomes":
            primary_unit = "outcomes"
            if primary_status == "confirmed" and total_outcomes is not None:
                primary_value = Decimal(total_outcomes)
        elif req.objective == "net_value":
            primary_unit = "USD"
            if primary_status == "confirmed" and total_outcomes is not None:
                if ad_id in constraints.ad_contribution_overrides:
                    # Signed per-unit net contribution (already reflects returns/credits)
                    unit_contrib = constraints.ad_contribution_overrides[ad_id]
                    primary_value = unit_contrib * Decimal(total_outcomes) - total_spend
                elif req.outcome_value_usd is not None:
                    unit_contrib = req.outcome_value_usd - (req.incentive_cost_usd or Decimal("0"))
                    primary_value = unit_contrib * Decimal(total_outcomes) - total_spend
                if primary_value is not None and total_spend > Decimal("0"):
                    net_value_per_dollar = primary_value / total_spend

        # --- Secondary aggregation (summed numerators / summed denominators) ---
        sec_num: Optional[int] = None
        sec_den: Optional[int] = None
        sec_val: Optional[Decimal] = None
        sec_best: Optional[Decimal] = None
        sec_worst: Optional[Decimal] = None

        if all(a.secondary_status == "confirmed" for a in group):
            sec_num = sum(a.secondary_numerator or 0 for a in group)
            sec_den = sum(a.secondary_denominator or 0 for a in group)
            if sec_den > 0:
                sec_val = (Decimal(100) * Decimal(sec_num)) / Decimal(sec_den)
                sec_status: MetricStatus = "confirmed"
            else:
                sec_status = "unavailable"
        elif any(a.secondary_status == "pending" for a in group):
            sec_status = "pending"
        else:
            sec_status = "unavailable"

        meets_limit = _check_secondary_limit(
            sec_val, req.secondary_operator, req.secondary_limit_pct, sec_status
        )

        # --- Bounded audit override (e.g. case_642 / case_643) ---
        del_ids = {a.delivery_id for a in group}
        audit_rule = _match_bounded_audit(ad_id, scope_id, del_ids, constraints.bounded_audits)
        if audit_rule is not None and audit_rule.total_cohort > 0:
            cohort = Decimal(audit_rule.total_cohort)
            sec_best = (Decimal(100) * Decimal(audit_rule.known_events)) / cohort
            sec_worst = (
                Decimal(100) * Decimal(audit_rule.known_events + audit_rule.unresolved_count)
            ) / cohort
            limit_to_use = (
                audit_rule.worst_case_limit_pct
                if audit_rule.worst_case_limit_pct is not None
                else req.secondary_limit_pct
            )
            sec_num = audit_rule.known_events
            sec_den = audit_rule.total_cohort
            sec_val = sec_worst if req.secondary_operator == "<=" else sec_best
            sec_status = "partial_window"
            if req.secondary_operator == "<=":
                meets_limit = sec_worst <= limit_to_use
            else:
                meets_limit = sec_best >= limit_to_use

        # --- Extra safety checks (e.g. case_429 separate zero-misroute check) ---
        extra_failures: list[str] = []
        for chk in effective_extra_checks:
            chk_results = [a.extra_secondary_results.get(chk.metric, {}) for a in group]
            if any(r.get("passed") is False for r in chk_results):
                extra_failures.append(f"failed_extra_check:{chk.metric}")
            elif any(r.get("passed") is None for r in chk_results):
                extra_failures.append(f"unresolved_extra_check:{chk.metric}")

        # --- Agent-specified exclusions (e.g. creative disapproval) ---
        agent_exclusions: list[str] = []
        for ex in constraints.excluded_placements:
            if ex.ad_id == ad_id and (ex.scope_id is None or ex.scope_id == scope_id):
                agent_exclusions.append(f"agent_excluded:{ex.reason}")

        # --- Caps & eligibility ---
        ad_limit_cap, ad_limit_ids, gov_limit_id, future_only = _active_ad_limit(
            limits_by_pair.get((scope_id, ad_id), []), req.decision_deadline
        )
        caps = [c for c in (scope.max_spend_usd, ad_limit_cap) if c is not None]
        effective_cap = min(caps) if caps else None

        exclusion_reasons: list[str] = []
        if ad_source != "campaign":
            exclusion_reasons.append(f"non_campaign_ad ({ad_source})")
        if not scope.eligible:
            exclusion_reasons.append("ineligible_scope")
        if future_only:
            exclusion_reasons.append("future_only_ad_limit")
        if effective_cap is not None and effective_cap <= Decimal("0"):
            exclusion_reasons.append("zero_spend_cap")
        if primary_status != "confirmed":
            exclusion_reasons.append(f"primary_{primary_status}")
        elif primary_value is None:
            exclusion_reasons.append("primary_undefined_zero_outcomes")
        if meets_limit is False:
            exclusion_reasons.append("failed_secondary_limit")
        elif meets_limit is None:
            exclusion_reasons.append(f"secondary_{sec_status}")
        exclusion_reasons.extend(extra_failures)
        exclusion_reasons.extend(agent_exclusions)

        candidates.append(
            Candidate(
                ad_id=ad_id,
                scope_id=scope_id,
                ad_source=ad_source,
                scope_eligible=scope.eligible,
                scope_max_spend_usd=scope.max_spend_usd,
                ad_limit_max_spend_usd=ad_limit_cap,
                ad_limit_ids=ad_limit_ids,
                governing_ad_limit_id=gov_limit_id,
                ad_limit_future_only=future_only,
                effective_cap_usd=effective_cap,
                total_spend_usd=total_spend,
                qualifying_outcomes=total_outcomes,
                primary_metric_name=req.objective,
                primary_value=primary_value,
                primary_unit=primary_unit,
                primary_status=primary_status,
                net_value_per_dollar=net_value_per_dollar,
                secondary_metric_name=req.secondary_metric,
                secondary_numerator=sec_num,
                secondary_denominator=sec_den,
                secondary_value_pct=sec_val,
                secondary_best_case_pct=sec_best,
                secondary_worst_case_pct=sec_worst,
                secondary_status=sec_status,
                secondary_operator=req.secondary_operator,
                secondary_limit_pct=req.secondary_limit_pct,
                meets_secondary_limit=meets_limit,
                fundable=len(exclusion_reasons) == 0,
                exclusion_reasons=exclusion_reasons,
                assessments=group,
            )
        )

    return assessments, candidates
