"""Shared guardrailed tool suite used by both the AllocationAgent and the Independent Evaluator."""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Callable, Optional

from allocation import build_plan
from creative import CreativeInspector
from evidence import DatasetStore
from measurement import reconcile_case
from measurement.reconciler import classify_ad_limits, round_display
from models import (
    AdLimitRecord,
    AdRecord,
    AllocationConstraints,
    Candidate,
    CaseEvidence,
    DeliveryAssessment,
    ExtraSafetyCheck,
    FixedPackageLeg,
    FixedPackageOption,
    PlanResult,
)


def derive_single_booking_packages(
    evidence: CaseEvidence,
    candidates: list[Candidate],
) -> list[FixedPackageOption]:
    """Deterministically build mutually exclusive single-booking packages for 'Round the projected count down' cases.

    Uses exact floor(quote * qualifying_outcomes / historical_spend) from settled SQLite records.
    """
    req = evidence.request
    if "round the projected count down" not in req.question.lower():
        return []

    limits_by_pair: dict[tuple[str, str], list[AdLimitRecord]] = defaultdict(list)
    for lim in evidence.ad_limits:
        limits_by_pair[(lim.scope_id, lim.ad_id)].append(lim)

    raw_options: list[FixedPackageOption] = []
    for c in candidates:
        if not c.fundable or c.total_spend_usd <= Decimal("0") or c.qualifying_outcomes is None:
            continue
        gov, _, _ = classify_ad_limits(limits_by_pair.get((c.scope_id, c.ad_id), []), req.decision_deadline)
        quote = gov.max_spend_usd if (gov and gov.max_spend_usd and gov.max_spend_usd > 0) else c.effective_cap_usd
        if quote is None or quote <= Decimal("0"):
            continue
        # Exact integer floor: floor(quote * qualifying_outcomes / total_spend_usd)
        projected = (quote * Decimal(c.qualifying_outcomes)) // c.total_spend_usd
        opt_name = f"{c.ad_id}@{c.scope_id}"
        raw_options.append(
            FixedPackageOption(
                option_name=opt_name,
                legs=[
                    FixedPackageLeg(
                        ad_id=c.ad_id,
                        scope_id=c.scope_id,
                        spend_usd=quote,
                        expected_outcomes=projected,
                        expected_sec_numerator=Decimal(c.secondary_numerator or 0),
                        expected_sec_denominator=Decimal(c.secondary_denominator or 0),
                    )
                ],
                conflicts_with=[],
                account_wide_secondary_check=True,
            )
        )

    if not raw_options:
        return []

    # Mutually exclusive: at most one single-booking quote may be selected
    all_names = [o.option_name for o in raw_options]
    for opt in raw_options:
        opt.conflicts_with = [n for n in all_names if n != opt.option_name]
    return raw_options

# Gemini Interactions API function tool definitions (shared by agent and optional LLM evaluator)
TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "type": "function",
        "name": "get_reconciled_candidates",
        "description": (
            "Retrieve all deliveries and reconciled (ad_id, scope_id) candidates for this case, "
            "strictly filtered by as_of. Returns exact Decimal primary/secondary metrics, statuses, "
            "scope caps, ad_limits (with reasons), ad copy/CTA, and video segment timestamps."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "extra_safety_metrics": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional extra secondary_reports metric names to inspect (e.g. live_mode_misrouting_rate).",
                }
            },
        },
    },
    {
        "type": "function",
        "name": "get_ab_comparisons",
        "description": (
            "Retrieve all completed A/B comparisons linked to this case's deliveries (filtered by reported_on <= as_of), "
            "grouped by comparison_id and arm_id with each arm's spend, outcomes, and secondary rate."
        ),
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "type": "function",
        "name": "get_reference_record",
        "description": (
            "Look up an explicitly named historical or peer delivery_id, ad_id, or scope_id outside this case "
            "(strictly filtered by <= as_of)."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "delivery_id": {"type": "string"},
                "ad_id": {"type": "string"},
                "scope_id": {"type": "string"},
            },
        },
    },
    {
        "type": "function",
        "name": "inspect_creative",
        "description": (
            "Visually inspect the actual image or video file for an ad_id (plus copy, CTA, and video segment timestamps). "
            "Use when visual approval could change funding, or when recommending a creative edit, timestamped shot, or new brief."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "ad_id": {"type": "string", "description": "The ad_id to inspect."},
                "question_focus": {
                    "type": "string",
                    "description": "What specific visual detail, on-screen text, shot, or approval cue to verify.",
                },
                "start_ms": {
                    "type": "integer",
                    "description": "Optional start of served video window in milliseconds.",
                },
                "end_ms": {
                    "type": "integer",
                    "description": "Optional end of served video window in milliseconds.",
                },
            },
            "required": ["ad_id", "question_focus"],
        },
    },
    {
        "type": "function",
        "name": "compute_allocation_plan",
        "description": (
            "Run the deterministic allocation engine with optional prose-extracted constraints. "
            "ALWAYS call this before producing your final answer so all dollar amounts and limits are verified."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "shared_caps": {
                    "type": "array",
                    "description": "Shared spend caps across multiple ads and/or scopes (only include caps effective/published <= as_of).",
                    "items": {
                        "type": "object",
                        "properties": {
                            "ad_ids": {"type": "array", "items": {"type": "string"}},
                            "scope_ids": {"type": "array", "items": {"type": "string"}},
                            "max_spend_usd": {"type": "number"},
                            "source_note": {"type": "string"},
                        },
                        "required": ["max_spend_usd"],
                    },
                },
                "ad_contribution_overrides": {
                    "type": "object",
                    "description": "Map of ad_id -> signed net contribution per qualifying unit in USD (for net_value cases where prose specifies per-product contribution).",
                    "additionalProperties": {"type": "number"},
                },
                "bounded_audits": {
                    "type": "array",
                    "description": "Bounded quality audits where prose specifies cohort size, adjudicated count, unresolved count, and known events.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "ad_id": {"type": "string"},
                            "scope_id": {"type": "string"},
                            "delivery_id": {"type": "string"},
                            "total_cohort": {"type": "integer"},
                            "adjudicated_count": {"type": "integer"},
                            "unresolved_count": {"type": "integer"},
                            "known_events": {"type": "integer"},
                            "worst_case_limit_pct": {"type": "number"},
                        },
                        "required": ["total_cohort", "adjudicated_count", "unresolved_count", "known_events"],
                    },
                },
                "extra_safety_checks": {
                    "type": "array",
                    "description": "Additional secondary_reports safety checks required separately from the main secondary_metric.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "metric": {"type": "string"},
                            "operator": {"type": "string", "enum": ["<=", ">="]},
                            "limit_pct": {"type": "number"},
                            "require_zero_count": {"type": "boolean"},
                        },
                        "required": ["metric"],
                    },
                },
                "fixed_packages": {
                    "type": "array",
                    "description": "Indivisible fixed booking options (cannot be prorated) with optional pairwise conflicts.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "option_name": {"type": "string"},
                            "conflicts_with": {"type": "array", "items": {"type": "string"}},
                            "account_wide_secondary_check": {"type": "boolean"},
                            "legs": {
                                "type": "array",
                                "items": {
                                    "type": "object",
                                    "properties": {
                                        "ad_id": {"type": "string"},
                                        "scope_id": {"type": "string"},
                                        "spend_usd": {"type": "number"},
                                        "expected_outcomes": {"type": "number"},
                                        "expected_sec_numerator": {"type": "number"},
                                        "expected_sec_denominator": {"type": "number"},
                                    },
                                    "required": ["ad_id", "scope_id", "spend_usd", "expected_outcomes"],
                                },
                            },
                        },
                        "required": ["option_name", "legs"],
                    },
                },
                "excluded_placements": {
                    "type": "array",
                    "description": "Placements blocked by creative disapproval or explicit prose restrictions.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "ad_id": {"type": "string"},
                            "scope_id": {"type": "string"},
                            "reason": {"type": "string"},
                        },
                        "required": ["ad_id", "reason"],
                    },
                },
                "max_single_block_only": {
                    "type": "boolean",
                    "description": "True if the request specifies funding only a single winning block/product rather than splitting across multiple.",
                },
            },
        },
    },
    {
        "type": "function",
        "name": "price_proposed_test",
        "description": (
            "Compute total estimated cost of a proposed future test (arms + setup fee) and check whether it fits "
            "the post-rollout unallocated budget and optional result deadline."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "arm_cost_usd": {"type": "number"},
                "num_arms": {"type": "integer"},
                "setup_fee_usd": {"type": "number"},
                "delivery_days": {"type": "integer"},
                "reporting_days": {"type": "integer"},
                "result_deadline": {"type": "string", "description": "Optional YYYY-MM-DD deadline for test results."},
            },
            "required": ["arm_cost_usd"],
        },
    },
]

# Read-only subset of tools suitable for an independent evaluator agent
EVALUATOR_TOOL_DEFINITIONS: list[dict[str, Any]] = [
    t
    for t in TOOL_DEFINITIONS
    if t["name"]
    in (
        "get_reconciled_candidates",
        "get_ab_comparisons",
        "get_reference_record",
        "inspect_creative",
        "price_proposed_test",
    )
]


class CaseToolbox:
    """Case-scoped, as_of-locked tool executor shared by AllocationAgent and Evaluator."""

    def __init__(
        self,
        evidence: CaseEvidence,
        store: DatasetStore,
        *,
        get_client_fn: Optional[Callable[[], Any]] = None,
        model: str = "gemini-3.5-flash-lite",
        usage_tracker: Any = None,
        estimate_cost_fn: Optional[Callable[[str, int, int], float]] = None,
        creative_inspector: Optional[CreativeInspector] = None,
        timeout_seconds: float = 90.0,
    ) -> None:
        self.evidence = evidence
        self.store = store
        self.get_client_fn = get_client_fn
        self.model = model
        self.usage_tracker = usage_tracker
        self.estimate_cost_fn = estimate_cost_fn
        self.creative_inspector = creative_inspector
        self.timeout_seconds = timeout_seconds

        self.active_constraints = AllocationConstraints()
        self.last_assessments, self.last_candidates = reconcile_case(
            evidence, self.active_constraints
        )
        self.locked_plan: Optional[PlanResult] = None
        self.last_test_pricing: Optional[dict[str, Any]] = None

    def get_reconciled_candidates(self, args: dict[str, Any]) -> dict[str, Any]:
        req = self.evidence.request
        extra_names = args.get("extra_safety_metrics") or []
        temp_constraints = self.active_constraints.model_copy(deep=True)
        if extra_names:
            existing = {c.metric for c in temp_constraints.extra_safety_checks}
            for m in extra_names:
                if m not in existing:
                    temp_constraints.extra_safety_checks.append(ExtraSafetyCheck(metric=m))
        assessments, candidates = reconcile_case(self.evidence, temp_constraints)
        self.last_assessments, self.last_candidates = assessments, candidates

        all_sec_metrics = sorted({s.metric for s in self.evidence.secondary_reports})
        scope_map = {s.scope_id: s for s in self.evidence.scopes}
        raw_limits_by_pair: dict[tuple[str, str], list[AdLimitRecord]] = defaultdict(list)
        for lim in self.evidence.ad_limits:
            raw_limits_by_pair[(lim.scope_id, lim.ad_id)].append(lim)

        def _fmt_lim(lim: AdLimitRecord) -> dict[str, Any]:
            return {
                "limit_id": lim.limit_id,
                "max_spend_usd": str(lim.max_spend_usd) if lim.max_spend_usd is not None else None,
                "remaining_capacity": lim.remaining_capacity,
                "effective_on": str(lim.effective_on) if lim.effective_on else None,
                "reported_on": str(lim.reported_on),
                "reason": lim.reason,
            }

        segs_by_delivery: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for seg in self.evidence.video_segments:
            segs_by_delivery[seg.delivery_id].append(
                {
                    "segment_report_id": seg.segment_report_id,
                    "start_ms": seg.segment_start_ms,
                    "end_ms": seg.segment_end_ms,
                    "playbacks_at_start": seg.playbacks_at_start,
                    "playbacks_at_end": seg.playbacks_at_end,
                    "cta_clicks": seg.cta_clicks,
                }
            )

        cand_rows = []
        for c in candidates:
            sc = scope_map[c.scope_id]
            ad = self.evidence.ads.get(c.ad_id)
            gov_lim, sup_lims, fut_lims = classify_ad_limits(
                raw_limits_by_pair.get((c.scope_id, c.ad_id), []), req.decision_deadline
            )
            cand_rows.append(
                {
                    "ad_id": c.ad_id,
                    "scope_id": c.scope_id,
                    "region": sc.region,
                    "audience": sc.audience,
                    "language": sc.language,
                    "ad_source": c.ad_source,
                    "scope_eligible": c.scope_eligible,
                    "scope_max_spend_usd": str(c.scope_max_spend_usd) if c.scope_max_spend_usd is not None else None,
                    "governing_ad_limit": _fmt_lim(gov_lim) if gov_lim else None,
                    "superseded_ad_limits": [_fmt_lim(l) for l in sup_lims],
                    "future_ad_limits": [_fmt_lim(l) for l in fut_lims],
                    "total_spend_usd": str(c.total_spend_usd),
                    "qualifying_outcomes": c.qualifying_outcomes,
                    "primary_value": round_display(c.primary_value, 4),
                    "primary_status": c.primary_status,
                    "net_value_per_dollar": round_display(c.net_value_per_dollar, 4),
                    "secondary_numerator": c.secondary_numerator,
                    "secondary_denominator": c.secondary_denominator,
                    "secondary_value_pct": round_display(c.secondary_value_pct, 2),
                    "secondary_status": c.secondary_status,
                    "meets_secondary_limit": c.meets_secondary_limit,
                    "fundable": c.fundable,
                    "exclusion_reasons": c.exclusion_reasons,
                    "ad_copy": ad.ad_copy if ad else None,
                    "cta": ad.cta if ad else None,
                    "media_path": ad.media_path if ad else None,
                    "deliveries": [
                        {
                            "delivery_id": a.delivery_id,
                            "delivery_date": str(a.delivery_date),
                            "spend_usd": str(a.spend_usd),
                            "primary_report_id": a.primary_report_id,
                            "primary_settles_on": str(a.primary_settles_on) if a.primary_settles_on else None,
                            "secondary_report_id": a.secondary_report_id,
                            "secondary_settles_on": str(a.secondary_settles_on) if a.secondary_settles_on else None,
                            "extra_secondary_results": a.extra_secondary_results,
                            "video_segments": segs_by_delivery.get(a.delivery_id, []),
                        }
                        for a in c.assessments
                    ],
                }
            )
        return {
            "as_of": req.as_of.isoformat(),
            "available_secondary_metrics_in_case": all_sec_metrics,
            "excluded_post_cutoff_count": len(self.evidence.excluded_records),
            "candidates": cand_rows,
        }

    def get_ab_comparisons(self, _: dict[str, Any]) -> dict[str, Any]:
        if not self.evidence.ab_tests:
            return {"comparisons": []}
        assess_by_del = {a.delivery_id: a for a in self.last_assessments}
        grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for row in self.evidence.ab_tests:
            a = assess_by_del.get(row.delivery_id)
            grouped[row.comparison_id].append(
                {
                    "arm_id": row.arm_id,
                    "delivery_id": row.delivery_id,
                    "ad_id": a.ad_id if a else None,
                    "scope_id": a.scope_id if a else None,
                    "assignment_method": row.assignment_method,
                    "changed_element": row.changed_element,
                    "held_fixed": row.held_fixed,
                    "reported_on": str(row.reported_on),
                    "spend_usd": str(a.spend_usd) if a else None,
                    "qualifying_outcomes": a.qualifying_outcomes if a else None,
                    "primary_status": a.primary_status if a else None,
                    "secondary_numerator": a.secondary_numerator if a else None,
                    "secondary_denominator": a.secondary_denominator if a else None,
                    "secondary_rate_pct": round_display(a.secondary_rate_pct, 2) if a else None,
                    "secondary_status": a.secondary_status if a else None,
                }
            )
        return {
            "comparisons": [
                {"comparison_id": cid, "arms": arms} for cid, arms in grouped.items()
            ]
        }

    def get_reference_record(self, args: dict[str, Any]) -> dict[str, Any]:
        return self.store.get_reference_record(
            as_of=self.evidence.request.as_of,
            delivery_id=args.get("delivery_id"),
            ad_id=args.get("ad_id"),
            scope_id=args.get("scope_id"),
        )

    def inspect_creative(self, args: dict[str, Any]) -> dict[str, Any]:
        req = self.evidence.request
        ad_id = args["ad_id"]
        focus = args.get("question_focus", "Describe key scenes, on-screen text, and timestamps.")
        start_ms = args.get("start_ms")
        end_ms = args.get("end_ms")
        ad = self.evidence.ads.get(ad_id)
        if ad is None:
            ref = self.store.get_reference_record(as_of=req.as_of, ad_id=ad_id)
            if ref.get("ad"):
                ad = AdRecord(**ref["ad"])
        ad_del_ids = {d.delivery_id for d in self.evidence.deliveries if d.ad_id == ad_id}
        ad_segs = [s for s in self.evidence.video_segments if s.delivery_id in ad_del_ids]
        # Clamp inspection to the exact delivered video window when video_segments exist
        if ad_segs:
            del_start = min(s.segment_start_ms for s in ad_segs)
            del_end = max(s.segment_end_ms for s in ad_segs)
            if start_ms is None:
                start_ms = del_start
            if end_ms is None:
                end_ms = del_end
        inspector = self.creative_inspector or CreativeInspector(self.store.dataset_dir)
        if self.get_client_fn is None:
            return {"status": "unavailable", "error": "No LLM client configured for visual inspection."}
        return inspector.inspect_asset(
            case_id=req.case_id,
            ad=ad,
            question_focus=focus,
            client=self.get_client_fn(),
            model=self.model,
            usage_tracker=self.usage_tracker,
            estimate_cost_fn=self.estimate_cost_fn,
            start_ms=int(start_ms) if start_ms is not None else None,
            end_ms=int(end_ms) if end_ms is not None else None,
            video_segments=ad_segs,
            timeout_seconds=self.timeout_seconds,
        )

    def compute_allocation_plan(self, args: dict[str, Any]) -> dict[str, Any]:
        self.active_constraints = AllocationConstraints.model_validate(args or {})
        assessments, candidates = reconcile_case(self.evidence, self.active_constraints)
        # Deterministically enforce single-booking floored quote projections when requested
        auto_pkgs = derive_single_booking_packages(self.evidence, candidates)
        if auto_pkgs:
            self.active_constraints.fixed_packages = auto_pkgs
        plan = build_plan(self.evidence, candidates, self.active_constraints)
        self.last_assessments, self.last_candidates, self.locked_plan = assessments, candidates, plan
        return {
            "allocations": [
                {
                    "ad_variant_id": a.ad_variant_id,
                    "scope_id": a.scope["scope_id"],
                    "allocation_usd": str(a.allocation_usd),
                }
                for a in plan.allocations
            ],
            "unallocated_budget_usd": str(plan.unallocated_budget_usd),
            "decision_metrics": plan.decision_metrics,
            "fixed_packages_evaluated": [
                {
                    "option_name": o.option_name,
                    "legs": [
                        {
                            "ad_id": l.ad_id,
                            "scope_id": l.scope_id,
                            "spend_usd": str(l.spend_usd),
                            "projected_outcomes": str(l.expected_outcomes),
                        }
                        for l in o.legs
                    ],
                }
                for o in self.active_constraints.fixed_packages
            ],
            "baseline_rationale": plan.rationale,
        }

    def price_proposed_test(
        self,
        args: dict[str, Any],
        available_override_usd: Optional[Decimal] = None,
    ) -> dict[str, Any]:
        req = self.evidence.request
        arm_cost = Decimal(str(args["arm_cost_usd"]))
        num_arms = int(args.get("num_arms", 2))
        setup_fee = Decimal(str(args.get("setup_fee_usd", 0)))
        est_cost = arm_cost * Decimal(num_arms) + setup_fee
        if available_override_usd is not None:
            avail = available_override_usd
        elif self.locked_plan is not None:
            avail = self.locked_plan.unallocated_budget_usd
        else:
            avail = req.budget_usd
        resp: dict[str, Any] = {
            "estimated_cost_usd": float(est_cost),
            "available_for_test_usd": float(avail),
            "fits_budget": est_cost <= avail,
        }
        dl_str = args.get("result_deadline")
        if dl_str:
            dl = date.fromisoformat(dl_str[:10])
            total_days = int(args.get("delivery_days", 0)) + int(args.get("reporting_days", 0))
            ready_date = req.as_of + timedelta(days=total_days)
            resp["estimated_ready_date"] = ready_date.isoformat()
            resp["fits_deadline"] = ready_date <= dl
        self.last_test_pricing = resp
        return resp

    def dispatch(self, tool_name: str, args: dict[str, Any]) -> tuple[Any, bool]:
        handlers: dict[str, Callable[[dict[str, Any]], Any]] = {
            "get_reconciled_candidates": self.get_reconciled_candidates,
            "get_ab_comparisons": self.get_ab_comparisons,
            "get_reference_record": self.get_reference_record,
            "inspect_creative": self.inspect_creative,
            "compute_allocation_plan": self.compute_allocation_plan,
            "price_proposed_test": self.price_proposed_test,
        }
        fn = handlers.get(tool_name)
        if fn is None:
            return {"error": f"Unknown tool: {tool_name}"}, True
        try:
            return fn(args), False
        except Exception as exc:  # noqa: BLE001
            return {"error": str(exc)}, True
