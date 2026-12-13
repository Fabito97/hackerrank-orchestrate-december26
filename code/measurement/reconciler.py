"""Delivery-level measurement reconciliation and candidate pooling."""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional

from models import (
    AdLimitRecord,
    Candidate,
    CaseEvidence,
    DeliveryAssessment,
    DeliveryRecord,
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


def _reconcile_delivery(
    delivery: DeliveryRecord,
    outcomes: list[OutcomeReport],
    secondaries: list[SecondaryReport],
    success_event: str,
    secondary_metric: str,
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
        # Sort by (is_replacement, reported_on, numeric report_id) and pick the latest governing row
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

    # --- 2. Secondary reports (resolved independently of outcome reports) ---
    matching_sec = [s for s in secondaries if s.metric == secondary_metric]
    settled_sec = [
        s
        for s in matching_sec
        if s.numerator is not None
        and s.denominator is not None
        and s.denominator > 0
        and s.settles_on is None
    ]
    pending_sec = [
        s for s in matching_sec if s.numerator is None or s.settles_on is not None
    ]

    sec_num: Optional[int] = None
    sec_den: Optional[int] = None
    sec_rate: Optional[Decimal] = None
    sec_status: MetricStatus = "unavailable"
    sec_report_id: Optional[str] = None
    sec_settles_on = None
    sec_window_days: Optional[int] = None
    superseded_sec_ids: list[str] = []

    if settled_sec:
        ordered_s = sorted(
            settled_sec,
            key=lambda s: (s.reported_on, _report_sort_key(s.report_id)),
        )
        chosen_s = ordered_s[-1]
        superseded_sec_ids = [s.report_id for s in ordered_s[:-1]] + [
            s.report_id for s in pending_sec
        ]
        sec_num = chosen_s.numerator
        sec_den = chosen_s.denominator
        assert sec_num is not None and sec_den is not None
        sec_rate = (Decimal(100) * Decimal(sec_num)) / Decimal(sec_den)
        sec_status = "confirmed"
        sec_report_id = chosen_s.report_id
        sec_window_days = chosen_s.window_days
    elif pending_sec:
        ordered_ps = sorted(
            pending_sec,
            key=lambda s: (s.reported_on, _report_sort_key(s.report_id)),
        )
        chosen_ps = ordered_ps[-1]
        sec_status = "pending"
        sec_report_id = chosen_ps.report_id
        sec_settles_on = chosen_ps.settles_on
        sec_den = chosen_ps.denominator
        sec_window_days = chosen_ps.window_days
        superseded_sec_ids = [s.report_id for s in ordered_ps[:-1]]
        notes.append(
            f"Secondary report {chosen_ps.report_id} pending (settles_on={chosen_ps.settles_on})"
        )
    else:
        notes.append(f"No secondary report for metric '{secondary_metric}' by cutoff")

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
        notes=notes,
    )


def _active_ad_limit(
    limits: list[AdLimitRecord],
    as_of_limit_date,
) -> tuple[Optional[Decimal], list[str]]:
    """Select the governing ad-specific spend cap from limits reported by cutoff."""
    if not limits:
        return None, []
    # Prefer limits effective on or before the decision deadline; take latest effective_on / reported_on
    applicable = [
        lim
        for lim in limits
        if lim.effective_on is None or lim.effective_on <= as_of_limit_date
    ]
    pool = applicable if applicable else limits
    ordered = sorted(
        pool,
        key=lambda lim: (
            lim.effective_on or lim.reported_on,
            lim.reported_on,
            _report_sort_key(lim.limit_id),
        ),
    )
    governing = ordered[-1]
    return governing.max_spend_usd, [lim.limit_id for lim in ordered]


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


def round_display(val: Optional[Decimal], places: int = 2) -> Optional[float]:
    if val is None:
        return None
    q = Decimal(10) ** (-places)
    return float(val.quantize(q, rounding=ROUND_HALF_UP))


def reconcile_case(evidence: CaseEvidence) -> tuple[list[DeliveryAssessment], list[Candidate]]:
    """Reconcile all deliveries in a case and pool them into (ad_id, scope_id) candidates."""
    req = evidence.request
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

    for d in evidence.deliveries:
        assessment = _reconcile_delivery(
            delivery=d,
            outcomes=outcomes_by_delivery.get(d.delivery_id, []),
            secondaries=sec_by_delivery.get(d.delivery_id, []),
            success_event=req.success_event,
            secondary_metric=req.secondary_metric,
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
        primary_unit = "USD"
        if req.objective == "cost_per_outcome":
            primary_unit = "USD"
            if primary_status == "confirmed" and total_outcomes is not None:
                if total_outcomes > 0:
                    primary_value = total_spend / Decimal(total_outcomes)
                else:
                    # Confirmed zero outcomes -> cost per outcome is undefined (null)
                    primary_value = None
        elif req.objective == "max_confirmed_outcomes":
            primary_unit = "outcomes"
            if primary_status == "confirmed" and total_outcomes is not None:
                primary_value = Decimal(total_outcomes)
        elif req.objective == "net_value":
            primary_unit = "USD"
            if (
                primary_status == "confirmed"
                and total_outcomes is not None
                and req.outcome_value_usd is not None
            ):
                unit_contrib = req.outcome_value_usd - (req.incentive_cost_usd or Decimal("0"))
                primary_value = unit_contrib * Decimal(total_outcomes) - total_spend

        # --- Secondary aggregation (summed numerators / summed denominators) ---
        sec_num: Optional[int] = None
        sec_den: Optional[int] = None
        sec_val: Optional[Decimal] = None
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

        # --- Caps & eligibility ---
        ad_limit_cap, ad_limit_ids = _active_ad_limit(
            limits_by_pair.get((scope_id, ad_id), []), req.decision_deadline
        )
        caps = [c for c in (scope.max_spend_usd, ad_limit_cap) if c is not None]
        effective_cap = min(caps) if caps else None

        exclusion_reasons: list[str] = []
        if ad_source != "campaign":
            exclusion_reasons.append(f"non_campaign_ad ({ad_source})")
        if not scope.eligible:
            exclusion_reasons.append("ineligible_scope")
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

        candidates.append(
            Candidate(
                ad_id=ad_id,
                scope_id=scope_id,
                ad_source=ad_source,
                scope_eligible=scope.eligible,
                scope_max_spend_usd=scope.max_spend_usd,
                ad_limit_max_spend_usd=ad_limit_cap,
                ad_limit_ids=ad_limit_ids,
                effective_cap_usd=effective_cap,
                total_spend_usd=total_spend,
                qualifying_outcomes=total_outcomes,
                primary_metric_name=req.objective,
                primary_value=primary_value,
                primary_unit=primary_unit,
                primary_status=primary_status,
                secondary_metric_name=req.secondary_metric,
                secondary_numerator=sec_num,
                secondary_denominator=sec_den,
                secondary_value_pct=sec_val,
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
