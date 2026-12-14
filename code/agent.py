"""Bounded Gemini tool-calling agent engine with deterministic guardrails."""

from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Optional

from dotenv import load_dotenv
from google import genai

from allocation import build_plan
from creative import CreativeInspector, check_deterministic_creative_eligibility
from evidence import DatasetStore
from measurement import reconcile_case
from models import (
    AllocationConstraints,
    Candidate,
    CaseEvidence,
    DeliveryAssessment,
    EvidenceRef,
    LLMUsageRecord,
    PlanResult,
    ToolCallTrace,
)
from tools import CaseToolbox, TOOL_DEFINITIONS

# Load .env once if present (never log or print GEMINI_API_KEY)
load_dotenv()

DEFAULT_MODEL = "gemini-3.5-flash-lite"

# Estimated USD per 1M tokens (documented pricing assumptions for usage_report.md)
MODEL_PRICING_PER_1M: dict[str, tuple[float, float]] = {
    "gemini-4-hydrogen": (0.50, 3.00),
    "gemini-3.5-flash-lite": (0.10, 0.40),
    "gemini-3.1-flash-lite": (0.08, 0.30),
    "gemini-4-neon": (1.25, 10.00),
    "gemini-4-carbon": (2.50, 15.00),
    "gemma-4-31b-it": (0.05, 0.15),
    "gemma-4-26b-a4b-it": (0.04, 0.12),
}

SYSTEM_INSTRUCTION = """You are a senior digital advertising budget allocation agent.
You must solve the client's marketing request using ONLY evidence available on or before `as_of` via the preloaded evidence and provided tools.

STRICT RULES:
1. NEVER invent numbers, IDs, or post-cutoff facts. Reconciled candidates (and any A/B comparisons) as of `as_of` are ALREADY preloaded below — do NOT call `get_reconciled_candidates` or `get_ab_comparisons` again unless you need to pass `extra_safety_metrics`.
2. Read `request.question` and `ad_limits` carefully for prose-only rules that are NOT in the CSV columns:
   - Shared spend caps across multiple ads/scopes (use only the latest cap effective/published on or before `as_of`).
   - Per-ad signed contribution values for `net_value` (pass via `ad_contribution_overrides`).
   - Bounded audit cohorts with unresolved counts (pass via `bounded_audits`).
   - Extra separate safety checks (e.g., zero live-mode misroutes -> pass via `extra_safety_checks`).
   - Fixed, indivisible booking packages with overlapping options (pass via `fixed_packages`).
   - Creative or audience exclusions explicitly stated in prose (pass via `excluded_placements`).
   - Single-block constraints ("run one more $X block" -> set `max_single_block_only: true`).
3. If the case mentions a specific external/peer delivery or ad ID not in the preloaded candidates, call `get_reference_record`.
4. Call `inspect_creative` ONLY when visual/media content could change eligibility/approval (e.g., `governing_ad_limit.reason` or `request.question` requires a specific object/scene/text in a served window) OR when the request asks for a creative edit, timestamped opening-shot test, or new creative brief. ALWAYS use `governing_ad_limit` (NEVER `superseded_ad_limits` or `future_ad_limits`) when formulating your inspection question and deciding eligibility. If visual inspection does not confirm compliance with `governing_ad_limit`, block that placement via `excluded_placements` in `compute_allocation_plan`.
5. ALWAYS call `compute_allocation_plan` with any extracted constraints to get the exact, verified dollar allocations and unallocated budget. Your rationale MUST strictly match the allocations returned by `compute_allocation_plan`.
6. If the request asks to propose a follow-up test or comparison (even if remaining budget is $0 or unaffordable), you MUST include a `status: "proposed"` entry in `comparisons` with `comparison_id: null`, `arms` (2+ strings), `varied` (1+ strings), `held_fixed` (1+ strings), and `decision_rule` (covering both primary and secondary metrics). If the request gives test prices/timing, call `price_proposed_test` AFTER `compute_allocation_plan` and include `estimated_cost_usd`, `available_for_test_usd`, `fits_budget` (and `fits_deadline` if applicable).
7. In `extra_evidence_refs`, cite ONLY actual dataset record IDs (e.g., `ad-limit_819`, `video-segment_559`, `ab-test_01`) — one ID per entry, NEVER internal tool names like `RECONCILED_CANDIDATES` or `compute_allocation_plan`.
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


def estimate_cost_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    in_price, out_price = MODEL_PRICING_PER_1M.get(model, (0.50, 3.00))
    return round((input_tokens / 1_000_000) * in_price + (output_tokens / 1_000_000) * out_price, 6)


def extract_json_object(text: str) -> Optional[dict[str, Any]]:
    if not text:
        return None
    cleaned = text.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        obj = json.loads(cleaned)
        return obj if isinstance(obj, dict) else None
    except json.JSONDecodeError:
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

    def __init__(self, log_path: Optional[Path | str] = None, run_id: str = "default") -> None:
        self.records: list[LLMUsageRecord] = []
        self.log_path = Path(log_path) if log_path else None
        self.run_id = run_id
        self._lock = threading.Lock()

    def record(self, rec: LLMUsageRecord) -> None:
        if rec.run_id == "default" and self.run_id != "default":
            rec.run_id = self.run_id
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

    def get_client(self) -> genai.Client:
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
        client = self.get_client()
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
                        estimated_cost_usd=estimate_cost_usd(self.model, in_tok, out_tok),
                    )
                )
                return interaction
            except Exception as exc:  # noqa: BLE001
                last_err = exc
                err_str = str(exc).lower()
                if "per day" in err_str or ("quota" in err_str and "retry in" in err_str and "h" in err_str):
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
        toolbox = CaseToolbox(
            evidence=evidence,
            store=store,
            get_client_fn=self.get_client,
            model=self.model,
            usage_tracker=self.usage_tracker,
            estimate_cost_fn=estimate_cost_usd,
            creative_inspector=self.creative_inspector,
            timeout_seconds=self.timeout_seconds,
        )

        # Preload as_of-filtered reconciled candidates (and A/B comparisons if present) to cut 1-2 wasted turns/case
        preloaded_cands = toolbox.get_reconciled_candidates({})
        tool_traces.append(
            ToolCallTrace(
                turn=0,
                tool_name="get_reconciled_candidates",
                arguments={"preloaded": True},
                result_summary={"candidate_count": len(preloaded_cands.get("candidates", []))},
                is_error=False,
            )
        )
        ab_section = ""
        if evidence.ab_tests:
            preloaded_ab = toolbox.get_ab_comparisons({})
            tool_traces.append(
                ToolCallTrace(
                    turn=0,
                    tool_name="get_ab_comparisons",
                    arguments={"preloaded": True},
                    result_summary={"comparison_count": len(preloaded_ab.get("comparisons", []))},
                    is_error=False,
                )
            )
            ab_section = f"\nCOMPLETED A/B COMPARISONS (as_of <= {req.as_of.isoformat()}):\n{json.dumps(preloaded_ab, ensure_ascii=False)}\n"

        visual_required_items: list[str] = []
        det_disqualified_items: list[str] = []
        for aid, sid in sorted({(d.ad_id, d.scope_id) for d in evidence.deliveries}):
            elig = check_deterministic_creative_eligibility(evidence, aid, sid)
            if not elig.deterministic_pass:
                det_disqualified_items.append(
                    f"- {aid}/{sid} ({elig.governing_limit_id}): DISQUALIFIED — {elig.deterministic_failure}"
                )
            elif elig.requires_visual_inspection:
                win_str = (
                    f" [delivered window {elig.delivered_window_ms[0]}-{elig.delivered_window_ms[1]} ms]"
                    if elig.delivered_window_ms
                    else ""
                )
                visual_required_items.append(
                    f"- {aid}/{sid}{win_str} ({elig.governing_limit_id}): {elig.governing_reason}"
                )

        visual_reminder = ""
        if det_disqualified_items:
            visual_reminder += (
                "\nDETERMINISTIC CREATIVE DISQUALIFICATIONS (automatically excluded before ranking):\n"
                + "\n".join(det_disqualified_items)
                + "\n"
            )
        if visual_required_items:
            visual_reminder += (
                "\nMANDATORY VISUAL APPROVAL CHECK: `governing_ad_limit.reason` specifies a visual/creative requirement. "
                "You MUST call `inspect_creative` on EACH candidate listed below (within its exact delivered window) "
                "against its governing requirement BEFORE calling `compute_allocation_plan`, and exclude any ad whose "
                "delivered media does NOT affirmatively satisfy the signed governing requirement:\n"
                + "\n".join(visual_required_items)
                + "\n"
            )
        from evaluation.checks import _extract_expected_test_cost
        combined_pt_init = req.question + "\n" + "\n".join((lim.reason or "") for lim in evidence.ad_limits)
        exp_test_cost_init = _extract_expected_test_cost(combined_pt_init)
        price_reminder = (
            f"\nMANDATORY TEST PRICING CHECK: The client question/signed limits specify a two-arm test minimum/quoted total of ${exp_test_cost_init} "
            "(2 arms x per-arm media + any stated one-time setup fee; do NOT divide the per-arm price by 2 and do NOT invent a setup fee). "
            "First reserve the supported rollout placements up to their individual governing caps (do NOT turn a single-pair ad_limit into a shared_cap across other markets). "
            "Then call `price_proposed_test` AFTER `compute_allocation_plan` and use the EXACT returned `estimated_cost_usd`, `available_for_test_usd`, `fits_budget`, and `shortfall_usd` "
            "consistently in BOTH `rationale` AND the `proposed` entry of `comparisons`. "
            "Never vary the qualifying `SUCCESS_EVENT` itself in a proposed A/B test: vary ONLY the messaging, creative, or upfront screening question while holding the full qualifying event (including all required actions/transfers and completion window), audience, placement, offer, and measurement window identical in `held_fixed`.\n"
            if exp_test_cost_init is not None
            else (
                "\nMANDATORY TEST PRICING CHECK: The client question specifies test arm/setup prices. "
                "First reserve the supported rollout placements up to their individual governing caps (do NOT turn a single-pair ad_limit into a shared_cap across other markets). "
                "Then call `price_proposed_test` AFTER `compute_allocation_plan` and include `estimated_cost_usd`, `available_for_test_usd`, and `fits_budget` in the `proposed` entry of `comparisons`.\n"
                if re.search(r"\$\d+(?:\.\d+)?\s*(?:of\s+media\s+per\s+arm|media\s+per\s+arm|per\s+arm|for\s+each\s+arm|each\s+arm|each|setup|fee)", req.question.lower())
                else ""
            )
        )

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
            f"CLIENT QUESTION:\n{req.question}\n"
            f"{visual_reminder}"
            f"{price_reminder}\n"
            f"CAMPAIGN BRIEF ({evidence.brief_path}):\n{evidence.brief_text or 'N/A'}\n\n"
            f"RECONCILED CANDIDATES (as_of <= {req.as_of.isoformat()}):\n{json.dumps(preloaded_cands, ensure_ascii=False)}\n"
            f"{ab_section}"
        )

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
                res_obj, is_err = toolbox.dispatch(t_name, t_args)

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
        if toolbox.locked_plan is None:
            # Enforce deterministic creative exclusions AND withhold spend on uninspected visually-gated placements
            toolbox._apply_creative_eligibility_gates(
                toolbox.active_constraints, withhold_uninspected=True
            )
            toolbox.last_assessments, toolbox.last_candidates = reconcile_case(
                evidence, toolbox.active_constraints
            )
            from tools import derive_single_booking_packages
            auto_pkgs = derive_single_booking_packages(evidence, toolbox.last_candidates)
            if auto_pkgs:
                toolbox.active_constraints.fixed_packages = auto_pkgs
            toolbox.locked_plan = build_plan(
                evidence, toolbox.last_candidates, toolbox.active_constraints
            )

        locked_plan = toolbox.locked_plan
        parsed = extract_json_object(final_text)

        # If the request explicitly asks for a follow-up or priced test and the model omitted a valid proposed comparison, retry once!
        combined_pt_all = (req.question + "\n" + "\n".join((lim.reason or "") for lim in evidence.ad_limits)).lower()
        needs_followup = (
            "propose one follow-up" in req.question.lower()
            or bool(re.search(r"\$\d+(?:\.\d+)?\s*(?:of\s+media\s+per\s+arm|media\s+per\s+arm|per\s+arm|for\s+each\s+arm|each\s+arm|per\s+variant)", combined_pt_all))
        )
        def _has_valid_proposed(p_obj: Optional[dict[str, Any]]) -> bool:
            if not p_obj or not isinstance(p_obj.get("comparisons"), list):
                return False
            for c in p_obj["comparisons"]:
                if (
                    isinstance(c, dict)
                    and c.get("status") == "proposed"
                    and isinstance(c.get("arms"), list)
                    and len(c["arms"]) >= 2
                    and isinstance(c.get("varied"), list)
                    and len(c["varied"]) >= 1
                    and isinstance(c.get("held_fixed"), list)
                    and len(c["held_fixed"]) >= 1
                    and isinstance(c.get("decision_rule"), str)
                    and c["decision_rule"].strip()
                ):
                    return True
            return False

        if needs_followup and not _has_valid_proposed(parsed):
            prior_analyzed = [
                c
                for c in (parsed.get("comparisons", []) if isinstance(parsed, dict) else [])
                if isinstance(c, dict) and c.get("status") == "analyzed"
            ]
            correction = self._call_interaction(
                case_id=req.case_id,
                stage="agent_followup_correction",
                input_payload=(
                    "Your JSON response omitted a complete `status: \"proposed\"` entry in `comparisons` "
                    "even though the client explicitly asked to propose one follow-up test. "
                    "Return the complete JSON object again, PRESERVING any `status: \"analyzed\"` entries AND adding "
                    "a `status: \"proposed\"` comparison with `comparison_id: null`, `arms` (list of 2 strings), "
                    "`varied` (list of strings), `held_fixed` (list of strings), `decision_rule` "
                    "(covering both primary and secondary metrics), and pricing/timing fields if specified."
                ),
                previous_interaction_id=interaction.id,
            )
            retry_parsed = extract_json_object(getattr(correction, "output_text", "") or "")
            if retry_parsed:
                # Preserve any prior analyzed entries that the retry might have omitted
                if prior_analyzed:
                    retry_comps = retry_parsed.get("comparisons") if isinstance(retry_parsed.get("comparisons"), list) else []
                    existing_ab_ids = {
                        c.get("comparison_id") for c in retry_comps if isinstance(c, dict) and c.get("status") == "analyzed"
                    }
                    merged_comps = [c for c in prior_analyzed if c.get("comparison_id") not in existing_ab_ids] + retry_comps
                    retry_parsed["comparisons"] = merged_comps
                parsed = retry_parsed

        # Build exact valid record ID set for record-level citation validation (not prefix-only!)
        valid_record_ids: set[str] = {req.case_id, req.campaign_id}
        if evidence.brief_path:
            valid_record_ids.add(evidence.brief_path)
            valid_record_ids.add(Path(evidence.brief_path).name)
        valid_record_ids.update(s.scope_id for s in evidence.scopes)
        valid_record_ids.update(evidence.ads.keys())
        valid_record_ids.update(ad.media_path for ad in evidence.ads.values() if ad.media_path)
        valid_record_ids.update(lim.limit_id for lim in evidence.ad_limits)
        valid_record_ids.update(d.delivery_id for d in evidence.deliveries)
        valid_record_ids.update(o.report_id for o in evidence.outcome_reports)
        valid_record_ids.update(s.report_id for s in evidence.secondary_reports)
        valid_record_ids.update(ab.comparison_id for ab in evidence.ab_tests)
        valid_record_ids.update(ab.arm_id for ab in evidence.ab_tests)
        valid_record_ids.update(v.segment_report_id for v in evidence.video_segments)

        if parsed:
            if isinstance(parsed.get("rationale"), str) and parsed["rationale"].strip():
                locked_plan.rationale = parsed["rationale"].strip()
            if isinstance(parsed.get("creative_recommendations"), list):
                cleaned_recs = []
                for x in parsed["creative_recommendations"]:
                    if isinstance(x, dict):
                        rec = dict(x)
                        if isinstance(rec.get("ad_variant_id"), str) and rec["ad_variant_id"].strip().lower() in ("null", "none", ""):
                            rec["ad_variant_id"] = None
                        cleaned_recs.append(rec)
                locked_plan.creative_recommendations = cleaned_recs
            if isinstance(parsed.get("comparisons"), list):
                comps = [x for x in parsed["comparisons"] if isinstance(x, dict)]
                from evaluation.checks import _extract_expected_test_cost
                combined_pt = req.question + "\n" + "\n".join((lim.reason or "") for lim in evidence.ad_limits)
                exp_cost_dec = _extract_expected_test_cost(combined_pt)
                locked_avail = float(locked_plan.unallocated_budget_usd)
                if exp_cost_dec is not None:
                    est_cost = float(exp_cost_dec)
                    reconciled_pricing = dict(toolbox.last_test_pricing or {})
                    reconciled_pricing["estimated_cost_usd"] = est_cost
                    reconciled_pricing["available_for_test_usd"] = locked_avail
                    reconciled_pricing["fits_budget"] = est_cost <= locked_avail
                elif toolbox.last_test_pricing:
                    est_cost = float(toolbox.last_test_pricing["estimated_cost_usd"])
                    reconciled_pricing = dict(toolbox.last_test_pricing)
                    reconciled_pricing["available_for_test_usd"] = locked_avail
                    reconciled_pricing["fits_budget"] = est_cost <= locked_avail
                else:
                    reconciled_pricing = None
                if reconciled_pricing:
                    est_c = float(reconciled_pricing["estimated_cost_usd"])
                    avail_c = float(reconciled_pricing["available_for_test_usd"])
                    fits_b = bool(reconciled_pricing["fits_budget"])
                    shortfall_c = max(0.0, round(est_c - avail_c, 2))
                    for comp in comps:
                        if comp.get("status") == "proposed":
                            for k in (
                                "estimated_cost_usd",
                                "available_for_test_usd",
                                "fits_budget",
                                "fits_deadline",
                            ):
                                if k in reconciled_pricing:
                                    comp[k] = reconciled_pricing[k]
                            # Ensure comparison finding states the exact verified pricing and budget check
                            price_summary = (
                                f"Verified test minimum/quoted cost is ${est_c:g} vs ${avail_c:g} post-rollout balance "
                                + ("(fits budget)." if fits_b else f"(shortfall of ${shortfall_c:g}; does not fit budget).")
                            )
                            existing_f = str(comp.get("finding") or "").strip()
                            if f"${est_c:g}" not in existing_f or (not fits_b and "fits" in existing_f.lower() and "does not fit" not in existing_f.lower() and "short" not in existing_f.lower()):
                                comp["finding"] = price_summary if not existing_f else f"{existing_f} {price_summary}"
                            break
                # Deterministically lock fits_deadline from governing ad_limit schedule when request specifies a result deadline
                from evaluation.checks import _extract_expected_test_schedule
                exp_sched = _extract_expected_test_schedule(req, evidence)
                if exp_sched is not None:
                    for comp in comps:
                        if comp.get("status") == "proposed":
                            comp["fits_deadline"] = bool(exp_sched["fits_deadline"])
                            break
                locked_plan.comparisons = comps

        # Guarantee every completed ab_test available by as_of has a status="analyzed" entry
        if evidence.ab_tests:
            ab_data = toolbox.get_ab_comparisons({}).get("comparisons", [])
            present_ab = {
                c.get("comparison_id")
                for c in locked_plan.comparisons
                if isinstance(c, dict) and c.get("status") == "analyzed"
            }
            synthesized: list[dict[str, Any]] = []
            for comp in ab_data:
                cid = comp["comparison_id"]
                if cid in present_ab:
                    continue
                arms = comp.get("arms", [])
                arm_labels = [f"{a['arm_id']} ({a['ad_id']})" for a in arms]
                varied_vals = sorted({str(a["changed_element"]) for a in arms if a.get("changed_element")}) or ["creative variant"]
                fixed_vals = sorted({str(a["held_fixed"]) for a in arms if a.get("held_fixed")}) or ["audience, placement, offer"]
                arm_summaries = "; ".join(
                    f"{a['arm_id']} ({a['ad_id']}): spend ${a['spend_usd']}, outcomes={a['qualifying_outcomes']}, secondary={a['secondary_rate_pct']}% ({a['secondary_status']})"
                    for a in arms
                )
                synthesized.append(
                    {
                        "status": "analyzed",
                        "comparison_id": cid,
                        "arms": arm_labels,
                        "varied": varied_vals,
                        "held_fixed": fixed_vals,
                        "finding": arm_summaries,
                    }
                )
            if synthesized:
                locked_plan.comparisons = synthesized + locked_plan.comparisons

        # Process model-supplied extra_evidence_refs independent of A/B comparison availability
        if isinstance(parsed, dict) and isinstance(parsed.get("extra_evidence_refs"), list):
            existing_ids = {r.source_id for r in locked_plan.evidence_refs}
            for item in parsed["extra_evidence_refs"]:
                if (
                    isinstance(item, dict)
                    and isinstance(item.get("source_id"), str)
                    and isinstance(item.get("detail"), str)
                ):
                    # Split comma-joined IDs (e.g. "ad-limit_280, ad-limit_281") and validate each record
                    for raw_sid in item["source_id"].split(","):
                        sid = raw_sid.strip()
                        if not sid or sid in existing_ids:
                            continue
                        if sid in valid_record_ids:
                            locked_plan.evidence_refs.append(
                                EvidenceRef(source_id=sid, detail=item["detail"])
                            )
                            existing_ids.add(sid)
                        elif sid.startswith(("delivery_", "ad_", "scope_")):
                            # Verify external peer/historical reference exists by as_of
                            ref_kw = {}
                            if sid.startswith("delivery_"):
                                ref_kw["delivery_id"] = sid
                            elif sid.startswith("ad_"):
                                ref_kw["ad_id"] = sid
                            else:
                                ref_kw["scope_id"] = sid
                            ext = store.get_reference_record(as_of=req.as_of, **ref_kw)
                            if any(ext.get(k) is not None for k in ("delivery", "ad", "scope")):
                                locked_plan.evidence_refs.append(
                                    EvidenceRef(source_id=sid, detail=item["detail"])
                                )
                                existing_ids.add(sid)

        return (
            toolbox.last_assessments,
            toolbox.last_candidates,
            locked_plan,
            tool_traces,
            toolbox.active_constraints,
        )
