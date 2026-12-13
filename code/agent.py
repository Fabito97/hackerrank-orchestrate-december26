"""Bounded Gemini tool-calling agent engine with deterministic guardrails."""

from __future__ import annotations

import json
import os
import re
import threading
import time
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, Optional

from dotenv import load_dotenv
from google import genai

from allocation import build_plan
from creative import CreativeInspector
from evidence import DatasetStore
from measurement import reconcile_case
from measurement.reconciler import round_display
from models import (
    AdRecord,
    AllocationConstraints,
    Candidate,
    CaseEvidence,
    DeliveryAssessment,
    EvidenceRef,
    LLMUsageRecord,
    PlanResult,
    ToolCallTrace,
)

# Load .env once if present (never log or print GEMINI_API_KEY)
load_dotenv()

DEFAULT_MODEL = "gemini-3.5-flash-lite"

# Estimated USD per 1M tokens (documented pricing assumptions for usage_report.md)
MODEL_PRICING_PER_1M: dict[str, tuple[float, float]] = {
    "gemini-4-hydrogen": (0.50, 3.00),
    "gemini-3.5-flash-lite": (0.10, 0.40),
    "gemini-4-neon": (1.25, 10.00),
    "gemini-4-carbon": (2.50, 15.00),
}

SYSTEM_INSTRUCTION = """You are a senior digital advertising budget allocation agent.
You must solve the client's marketing request using ONLY evidence available on or before `as_of` via the provided tools.

STRICT RULES:
1. NEVER invent numbers, IDs, or post-cutoff facts. Always call `get_reconciled_candidates` first to inspect verified metrics, caps, ad copy, and limits.
2. Read `request.question` and `ad_limits` carefully for prose-only rules that are NOT in the CSV columns:
   - Shared spend caps across multiple ads/scopes (use only the latest cap effective/published on or before `as_of`).
   - Per-ad signed contribution values for `net_value` (pass via `ad_contribution_overrides`).
   - Bounded audit cohorts with unresolved counts (pass via `bounded_audits`).
   - Extra separate safety checks (e.g., zero live-mode misroutes -> pass via `extra_safety_checks`).
   - Fixed, indivisible booking packages with overlapping options (pass via `fixed_packages`).
   - Creative or audience exclusions explicitly stated in prose (pass via `excluded_placements`).
   - Single-block constraints ("run one more $X block" -> set `max_single_block_only: true`).
3. If the case mentions an A/B test or comparison, call `get_ab_comparisons`.
4. If the case mentions a specific external/peer delivery or ad ID not in the case scopes, call `get_reference_record`.
5. Call `inspect_creative` whenever visual/media content could change eligibility/approval (e.g., an ad_limit or question requires a specific object/scene/text in a served window) OR when the request asks for a creative edit, timestamped opening-shot test, or new creative brief. Never guess what appears in an image or video from filenames or segment click counts alone. If visual inspection shows an ad fails a required placement condition, block it via `excluded_placements` in `compute_allocation_plan`.
6. ALWAYS call `compute_allocation_plan` with any extracted constraints to get the exact, verified dollar allocations and unallocated budget.
7. If the request asks to price a proposed future test against remaining budget or a deadline, call `price_proposed_test` AFTER `compute_allocation_plan` and include `estimated_cost_usd`, `available_for_test_usd`, `fits_budget` (and `fits_deadline` if applicable) in the `proposed` entry of `comparisons`.
8. Once you have the verified plan, reply with a single JSON object (no markdown fences) with these keys:
   {
     "rationale": "Concise explanation answering every part of the client's question, citing exact numbers and what could change the plan.",
     "creative_recommendations": [
       {"ad_variant_id": "ad_XX or null", "element": "...", "proposed_change": "...", "reference": "..."}
     ],
     "comparisons": [
       {"status": "analyzed or proposed", "comparison_id": "ab-test_XX or null", "arms": ["..."], "varied": ["..."], "held_fixed": ["..."], "finding": "...", "decision_rule": "..."}
     ],
     "extra_evidence_refs": [
       {"source_id": "...", "detail": "..."}
     ]
   }
   Use [] for empty lists. Do not include keys with null values unless required by the contract (`comparison_id: null` for proposed tests, `ad_variant_id: null` for brand-new creative ideas).
"""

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


def _estimate_cost_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    in_price, out_price = MODEL_PRICING_PER_1M.get(model, (0.50, 3.00))
    return round((input_tokens / 1_000_000) * in_price + (output_tokens / 1_000_000) * out_price, 6)


def _extract_json_object(text: str) -> Optional[dict[str, Any]]:
    if not text:
        return None
    cleaned = text.strip()
    # Strip markdown code fences if present
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        obj = json.loads(cleaned)
        return obj if isinstance(obj, dict) else None
    except json.JSONDecodeError:
        # Try finding outermost {...}
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end > start:
            try:
                obj = json.loads(cleaned[start : end + 1])
                return obj if isinstance(obj, dict) else None
            except json.JSONDecodeError:
                return None
    return None


class UsageTracker:
    """Thread-safe collector for token and cost usage across all LLM calls in a run."""

    def __init__(self, log_path: Optional[Path | str] = None) -> None:
        self.records: list[LLMUsageRecord] = []
        self.log_path = Path(log_path) if log_path else None
        self._lock = threading.Lock()

    def record(self, rec: LLMUsageRecord) -> None:
        with self._lock:
            self.records.append(rec)
            if self.log_path is not None:
                self.log_path.parent.mkdir(parents=True, exist_ok=True)
                with open(self.log_path, mode="a", encoding="utf-8") as f:
                    f.write(rec.model_dump_json() + "\n")


class AllocationAgent:
    """Bounded Gemini tool-calling agent executing within deterministic Phase 1/2 guardrails."""

    def __init__(
        self,
        model: str = DEFAULT_MODEL,
        max_turns: int = 6,
        max_retries: int = 3,
        thinking_level: str = "low",
        timeout_seconds: float = 90.0,
        usage_tracker: Optional[UsageTracker] = None,
        creative_inspector: Optional[CreativeInspector] = None,
    ) -> None:
        self.model = model
        self.max_turns = max_turns
        self.max_retries = max_retries
        self.thinking_level = thinking_level
        self.timeout_seconds = timeout_seconds
        self.usage_tracker = usage_tracker or UsageTracker()
        self.creative_inspector = creative_inspector
        self._client: Optional[genai.Client] = None
        self._client_lock = threading.Lock()

    def _get_client(self) -> genai.Client:
        with self._client_lock:
            if self._client is None:
                if not os.getenv("GEMINI_API_KEY"):
                    raise RuntimeError(
                        "GEMINI_API_KEY is not set. Add it to .env or your environment, or run with --no-llm."
                    )
                self._client = genai.Client()
            return self._client

    def _call_interaction(
        self,
        case_id: str,
        stage: str,
        input_payload: Any,
        previous_interaction_id: Optional[str] = None,
    ) -> Any:
        client = self._get_client()
        retries = 0
        last_err: Optional[Exception] = None
        for attempt in range(self.max_retries + 1):
            try:
                kwargs: dict[str, Any] = {
                    "model": self.model,
                    "input": input_payload,
                    "system_instruction": SYSTEM_INSTRUCTION,
                    "tools": TOOL_DEFINITIONS,
                    "generation_config": {"thinking_level": self.thinking_level},
                    "timeout": self.timeout_seconds,
                }
                if previous_interaction_id:
                    kwargs["previous_interaction_id"] = previous_interaction_id
                interaction = client.interactions.create(**kwargs)
                usage = getattr(interaction, "usage", None)
                in_tok = int(getattr(usage, "total_input_tokens", 0) or 0)
                out_tok = int(getattr(usage, "total_output_tokens", 0) or 0)
                th_tok = int(getattr(usage, "total_thought_tokens", 0) or 0)
                ca_tok = int(getattr(usage, "total_cached_tokens", 0) or 0)
                tot_tok = int(getattr(usage, "total_tokens", 0) or (in_tok + out_tok))
                self.usage_tracker.record(
                    LLMUsageRecord(
                        case_id=case_id,
                        stage=stage,
                        provider="google",
                        model=self.model,
                        input_tokens=in_tok,
                        output_tokens=out_tok,
                        thought_tokens=th_tok,
                        cached_tokens=ca_tok,
                        total_tokens=tot_tok,
                        retries=retries,
                        estimated_cost_usd=_estimate_cost_usd(self.model, in_tok, out_tok),
                    )
                )
                return interaction
            except Exception as exc:  # noqa: BLE001
                last_err = exc
                err_str = str(exc).lower()
                if "per day" in err_str or "quota" in err_str and "retry in" in err_str and "h" in err_str:
                    raise RuntimeError(f"Daily quota exhausted for {self.model}: {exc}") from exc
                retries += 1
                if attempt < self.max_retries:
                    time.sleep(min(2 ** attempt, 8))
        raise RuntimeError(f"Gemini interaction failed for {case_id}: {last_err}") from last_err

    def run_case(
        self,
        evidence: CaseEvidence,
        store: DatasetStore,
    ) -> tuple[
        list[DeliveryAssessment],
        list[Candidate],
        PlanResult,
        list[ToolCallTrace],
        AllocationConstraints,
    ]:
        """Run the bounded tool-calling loop for a single case and return locked deterministic plan."""
        req = evidence.request
        tool_traces: list[ToolCallTrace] = []

        # Mutable state locked by deterministic tools during this case's loop
        active_constraints = AllocationConstraints()
        last_assessments, last_candidates = reconcile_case(evidence, active_constraints)
        locked_plan: Optional[PlanResult] = None
        last_test_pricing: Optional[dict[str, Any]] = None

        # --- Guardrailed Tool Implementations ---
        def tool_get_reconciled_candidates(args: dict[str, Any]) -> dict[str, Any]:
            nonlocal last_assessments, last_candidates
            extra_names = args.get("extra_safety_metrics") or []
            temp_constraints = active_constraints.model_copy(deep=True)
            if extra_names:
                from models import ExtraSafetyCheck

                existing = {c.metric for c in temp_constraints.extra_safety_checks}
                for m in extra_names:
                    if m not in existing:
                        temp_constraints.extra_safety_checks.append(ExtraSafetyCheck(metric=m))
            assessments, candidates = reconcile_case(evidence, temp_constraints)
            last_assessments, last_candidates = assessments, candidates

            # Also expose all secondary metric names present in this case so agent spots extra checks!
            all_sec_metrics = sorted({s.metric for s in evidence.secondary_reports})
            scope_map = {s.scope_id: s for s in evidence.scopes}
            limits_by_pair: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
            for lim in evidence.ad_limits:
                limits_by_pair[(lim.scope_id, lim.ad_id)].append(
                    {
                        "limit_id": lim.limit_id,
                        "max_spend_usd": str(lim.max_spend_usd) if lim.max_spend_usd is not None else None,
                        "remaining_capacity": lim.remaining_capacity,
                        "effective_on": str(lim.effective_on) if lim.effective_on else None,
                        "reported_on": str(lim.reported_on),
                        "reason": lim.reason,
                    }
                )
            segs_by_delivery: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for seg in evidence.video_segments:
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
                ad = evidence.ads.get(c.ad_id)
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
                        "ad_limits": limits_by_pair.get((c.scope_id, c.ad_id), []),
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
                "excluded_post_cutoff_count": len(evidence.excluded_records),
                "candidates": cand_rows,
            }

        def tool_get_ab_comparisons(_: dict[str, Any]) -> dict[str, Any]:
            if not evidence.ab_tests:
                return {"comparisons": []}
            assess_by_del = {a.delivery_id: a for a in last_assessments}
            grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for row in evidence.ab_tests:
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

        def tool_get_reference_record(args: dict[str, Any]) -> dict[str, Any]:
            return store.get_reference_record(
                as_of=req.as_of,
                delivery_id=args.get("delivery_id"),
                ad_id=args.get("ad_id"),
                scope_id=args.get("scope_id"),
            )

        def tool_inspect_creative(args: dict[str, Any]) -> dict[str, Any]:
            ad_id = args["ad_id"]
            focus = args.get("question_focus", "Describe key scenes, on-screen text, and timestamps.")
            start_ms = args.get("start_ms")
            end_ms = args.get("end_ms")
            ad = evidence.ads.get(ad_id)
            if ad is None:
                ref = store.get_reference_record(as_of=req.as_of, ad_id=ad_id)
                if ref.get("ad"):
                    ad = AdRecord(**ref["ad"])
            ad_del_ids = {d.delivery_id for d in evidence.deliveries if d.ad_id == ad_id}
            ad_segs = [s for s in evidence.video_segments if s.delivery_id in ad_del_ids]
            inspector = self.creative_inspector or CreativeInspector(store.dataset_dir)
            return inspector.inspect_asset(
                case_id=req.case_id,
                ad=ad,
                question_focus=focus,
                client=self._get_client(),
                model=self.model,
                usage_tracker=self.usage_tracker,
                estimate_cost_fn=_estimate_cost_usd,
                start_ms=int(start_ms) if start_ms is not None else None,
                end_ms=int(end_ms) if end_ms is not None else None,
                video_segments=ad_segs,
                timeout_seconds=self.timeout_seconds,
            )

        def tool_compute_allocation_plan(args: dict[str, Any]) -> dict[str, Any]:
            nonlocal active_constraints, last_assessments, last_candidates, locked_plan
            active_constraints = AllocationConstraints.model_validate(args or {})
            assessments, candidates = reconcile_case(evidence, active_constraints)
            plan = build_plan(evidence, candidates, active_constraints)
            last_assessments, last_candidates, locked_plan = assessments, candidates, plan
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
                "baseline_rationale": plan.rationale,
            }

        def tool_price_proposed_test(args: dict[str, Any]) -> dict[str, Any]:
            nonlocal last_test_pricing
            arm_cost = Decimal(str(args["arm_cost_usd"]))
            num_arms = int(args.get("num_arms", 2))
            setup_fee = Decimal(str(args.get("setup_fee_usd", 0)))
            est_cost = arm_cost * Decimal(num_arms) + setup_fee
            avail = locked_plan.unallocated_budget_usd if locked_plan is not None else req.budget_usd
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
            last_test_pricing = resp
            return resp

        tool_dispatch = {
            "get_reconciled_candidates": tool_get_reconciled_candidates,
            "get_ab_comparisons": tool_get_ab_comparisons,
            "get_reference_record": tool_get_reference_record,
            "inspect_creative": tool_inspect_creative,
            "compute_allocation_plan": tool_compute_allocation_plan,
            "price_proposed_test": tool_price_proposed_test,
        }

        # --- Turn 1 User Prompt (compact, grounded, zero post-cutoff leakage) ---
        scope_summary = [
            {
                "scope_id": s.scope_id,
                "region": s.region,
                "audience": s.audience,
                "language": s.language,
                "eligible": s.eligible,
                "max_spend_usd": str(s.max_spend_usd) if s.max_spend_usd is not None else None,
            }
            for s in evidence.scopes
        ]
        initial_prompt = (
            f"CASE_ID: {req.case_id}\n"
            f"CAMPAIGN_ID: {req.campaign_id}\n"
            f"AS_OF (strict evidence cutoff): {req.as_of.isoformat()}\n"
            f"DECISION_DEADLINE: {req.decision_deadline.isoformat()}\n"
            f"BUDGET_USD: {req.budget_usd}\n"
            f"OBJECTIVE: {req.objective}\n"
            f"SUCCESS_EVENT: {req.success_event}\n"
            f"OUTCOME_VALUE_USD: {req.outcome_value_usd}\n"
            f"INCENTIVE_COST_USD: {req.incentive_cost_usd}\n"
            f"SECONDARY_METRIC: {req.secondary_metric} {req.secondary_operator} {req.secondary_limit_pct}%\n\n"
            f"CLIENT QUESTION:\n{req.question}\n\n"
            f"CAMPAIGN BRIEF ({evidence.brief_path}):\n{evidence.brief_text or 'N/A'}\n\n"
            f"CASE SCOPES:\n{json.dumps(scope_summary, ensure_ascii=False)}\n"
        )

        # --- Bounded Agent Loop ---
        interaction = self._call_interaction(
            case_id=req.case_id,
            stage="agent_turn_1",
            input_payload=initial_prompt,
        )

        final_text = ""
        for turn in range(1, self.max_turns + 1):
            steps = getattr(interaction, "steps", None) or []
            function_calls = [s for s in steps if getattr(s, "type", None) == "function_call"]

            if not function_calls:
                final_text = getattr(interaction, "output_text", "") or ""
                break

            result_steps: list[dict[str, Any]] = []
            for call in function_calls:
                t_name = call.name
                t_args = call.arguments if isinstance(call.arguments, dict) else {}
                handler = tool_dispatch.get(t_name)
                if handler is None:
                    res_obj: Any = {"error": f"Unknown tool: {t_name}"}
                    is_err = True
                else:
                    try:
                        res_obj = handler(t_args)
                        is_err = False
                    except Exception as exc:  # noqa: BLE001
                        res_obj = {"error": str(exc)}
                        is_err = True

                tool_traces.append(
                    ToolCallTrace(
                        turn=turn,
                        tool_name=t_name,
                        arguments=t_args,
                        result_summary=res_obj,
                        is_error=is_err,
                    )
                )
                result_steps.append(
                    {
                        "type": "function_result",
                        "call_id": call.id,
                        "name": t_name,
                        "result": json.dumps(res_obj, ensure_ascii=False),
                        "is_error": is_err,
                    }
                )

            if turn == self.max_turns:
                # Force final JSON answer on the last turn
                result_steps.append(
                    {
                        "type": "user_input",
                        "content": [
                            {
                                "type": "text",
                                "text": "You have reached the tool limit. Return your final JSON response now.",
                            }
                        ],
                    }
                )

            interaction = self._call_interaction(
                case_id=req.case_id,
                stage=f"agent_turn_{turn + 1}",
                input_payload=result_steps,
                previous_interaction_id=interaction.id,
            )
            final_text = getattr(interaction, "output_text", "") or ""

        # --- Contract Lock: always use deterministic PlanResult for all numeric & budget fields ---
        if locked_plan is None:
            last_assessments, last_candidates = reconcile_case(evidence, active_constraints)
            locked_plan = build_plan(evidence, last_candidates, active_constraints)

        parsed = _extract_json_object(final_text)
        if parsed:
            if isinstance(parsed.get("rationale"), str) and parsed["rationale"].strip():
                locked_plan.rationale = parsed["rationale"].strip()
            if isinstance(parsed.get("creative_recommendations"), list):
                locked_plan.creative_recommendations = [
                    x for x in parsed["creative_recommendations"] if isinstance(x, dict)
                ]
            if isinstance(parsed.get("comparisons"), list):
                comps = [x for x in parsed["comparisons"] if isinstance(x, dict)]
                if last_test_pricing:
                    for comp in comps:
                        if comp.get("status") == "proposed":
                            for k in ("estimated_cost_usd", "available_for_test_usd", "fits_budget", "fits_deadline"):
                                if k in last_test_pricing and k not in comp:
                                    comp[k] = last_test_pricing[k]
                            break
                locked_plan.comparisons = comps
            if isinstance(parsed.get("extra_evidence_refs"), list):
                existing_ids = {r.source_id for r in locked_plan.evidence_refs}
                for item in parsed["extra_evidence_refs"]:
                    if (
                        isinstance(item, dict)
                        and isinstance(item.get("source_id"), str)
                        and isinstance(item.get("detail"), str)
                        and item["source_id"] not in existing_ids
                    ):
                        locked_plan.evidence_refs.append(
                            EvidenceRef(source_id=item["source_id"], detail=item["detail"])
                        )
                        existing_ids.add(item["source_id"])

        return last_assessments, last_candidates, locked_plan, tool_traces, active_constraints
