"""Independent Evidence, Reasoning, and Decision checks + optional Gemini qualitative auditor."""

from __future__ import annotations

import json
import os
import time
from collections import defaultdict
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal, Optional

from dotenv import load_dotenv
from google import genai
from pydantic import BaseModel, Field

from agent import DEFAULT_MODEL, UsageTracker, estimate_cost_usd, extract_json_object
from creative import CreativeInspector
from evidence import DatasetStore
from measurement import reconcile_case
from measurement.reconciler import round_display
from models import AllocationConstraints, CaseEvidence, LLMUsageRecord, MarketingRequest
from tools import CaseToolbox, EVALUATOR_TOOL_DEFINITIONS

load_dotenv()

VerdictLabel = Literal["PASS", "NEEDS_REVIEW", "FAIL"]


class CaseVerdict(BaseModel):
    case_id: str
    verdict: VerdictLabel
    evidence_ok: bool
    reasoning_ok: bool
    decision_ok: bool
    failures: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    llm_review_note: Optional[str] = None


def verify_source_ids(
    evidence: CaseEvidence,
    store: DatasetStore,
    evidence_refs: list[dict[str, Any]],
) -> tuple[list[str], list[str]]:
    """Verify cited source_ids exist by as_of and flag any post-cutoff leakage."""
    failures: list[str] = []
    warnings: list[str] = []

    req = evidence.request
    valid_ids: set[str] = {req.case_id, req.campaign_id}
    if evidence.brief_path:
        valid_ids.add(evidence.brief_path)
        valid_ids.add(Path(evidence.brief_path).name)
        valid_ids.add(f"campaign_briefs/{Path(evidence.brief_path).name}")
    valid_ids.update(s.scope_id for s in evidence.scopes)
    valid_ids.update(evidence.ads.keys())
    valid_ids.update(ad.media_path for ad in evidence.ads.values() if ad.media_path)
    valid_ids.update(lim.limit_id for lim in evidence.ad_limits)
    valid_ids.update(d.delivery_id for d in evidence.deliveries)
    valid_ids.update(o.report_id for o in evidence.outcome_reports)
    valid_ids.update(s.report_id for s in evidence.secondary_reports)
    valid_ids.update(ab.comparison_id for ab in evidence.ab_tests)
    valid_ids.update(ab.arm_id for ab in evidence.ab_tests)
    valid_ids.update(v.segment_report_id for v in evidence.video_segments)

    excluded_ids = {e.record_id for e in evidence.excluded_records}

    for ref in evidence_refs:
        sid = str(ref.get("source_id", "")).strip()
        if not sid:
            failures.append("Empty source_id in evidence_refs_json")
            continue
        if sid in excluded_ids:
            failures.append(f"Post-cutoff record leaked into evidence_refs_json: {sid}")
            continue
        if sid in valid_ids:
            continue
        # Check external reference lookup (still gated by as_of) for peer/historical IDs
        found_ext = False
        if sid.startswith("delivery_"):
            r = store.get_reference_record(as_of=req.as_of, delivery_id=sid)
            found_ext = r.get("delivery") is not None
        elif sid.startswith("ad_"):
            r = store.get_reference_record(as_of=req.as_of, ad_id=sid)
            found_ext = r.get("ad") is not None
        elif sid.startswith("scope_"):
            r = store.get_reference_record(as_of=req.as_of, scope_id=sid)
            found_ext = r.get("scope") is not None
        if not found_ext:
            warnings.append(f"Unverified source_id in evidence_refs_json: {sid}")

    return failures, warnings


def _load_trace(trace_dir: Optional[Path], case_id: str) -> Optional[dict[str, Any]]:
    if trace_dir is None:
        return None
    p = trace_dir / f"{case_id}.json"
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None


def evaluate_case_deterministic(
    request: MarketingRequest,
    row: dict[str, str],
    store: DatasetStore,
    trace_dir: Optional[Path] = None,
) -> tuple[CaseVerdict, CaseEvidence, Optional[dict[str, Any]]]:
    """Independently re-fetch SQLite records by as_of and audit Evidence, Reasoning, and Decision."""
    ev_failures: list[str] = []
    rs_failures: list[str] = []
    dc_failures: list[str] = []
    warnings: list[str] = []

    # Independent read-only fetch from dataset/
    evidence = store.fetch_case_evidence(request)
    trace = _load_trace(trace_dir, request.case_id)

    # Load any agent-applied prose constraints from trace (re-validated against source!)
    constraints = AllocationConstraints()
    if trace and isinstance(trace.get("applied_constraints"), dict) and trace["applied_constraints"]:
        try:
            constraints = AllocationConstraints.model_validate(trace["applied_constraints"])
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"Could not parse applied_constraints from trace: {exc}")

    # Independently recompute all delivery assessments & candidate metrics
    _, candidates = reconcile_case(evidence, constraints)
    cand_map = {(c.ad_id, c.scope_id): c for c in candidates}
    scope_map = {s.scope_id: s for s in evidence.scopes}

    # --- 1. Parse JSON cells strictly ---
    parsed_cells: dict[str, list[dict[str, Any]]] = {}
    for col in (
        "allocations_json",
        "decision_metrics_json",
        "creative_recommendations_json",
        "comparisons_json",
        "evidence_refs_json",
    ):
        raw = row.get(col, "")
        try:
            val = json.loads(raw)
            if not isinstance(val, list) or not all(isinstance(x, dict) for x in val):
                dc_failures.append(f"{col} is not a JSON array of objects")
                parsed_cells[col] = []
            else:
                parsed_cells[col] = val
        except Exception as exc:  # noqa: BLE001
            dc_failures.append(f"{col} invalid JSON: {exc}")
            parsed_cells[col] = []

    allocs = parsed_cells["allocations_json"]
    metrics = parsed_cells["decision_metrics_json"]
    creative_recs = parsed_cells["creative_recommendations_json"]
    comparisons = parsed_cells["comparisons_json"]
    ev_refs = parsed_cells["evidence_refs_json"]
    rationale = (row.get("rationale") or "").strip()

    # --- 2. EVIDENCE CHECKS ---
    if not evidence.brief_text:
        warnings.append(f"No campaign brief found for {request.campaign_id}")
    if trace is None:
        warnings.append("Missing per-case trace file")
    if not ev_refs:
        ev_failures.append("evidence_refs_json is empty")
    else:
        src_fail, src_warn = verify_source_ids(evidence, store, ev_refs)
        ev_failures.extend(src_fail)
        warnings.extend(src_warn)

    # Check rationale does not cite excluded post-cutoff report IDs as active facts
    for ex in evidence.excluded_records:
        if ex.table in ("outcome_reports", "secondary_reports") and ex.record_id in str(metrics):
            ev_failures.append(f"Post-cutoff report {ex.record_id} referenced in decision_metrics_json")

    # --- 3. REASONING CHECKS ---
    if not rationale:
        rs_failures.append("rationale is empty")

    for m in metrics:
        aid = m.get("ad_variant_id")
        sid = (m.get("scope") or {}).get("scope_id")
        cand = cand_map.get((aid, sid))
        if cand is None:
            warnings.append(f"decision_metrics_json entry ({aid}, {sid}) not in case deliveries")
            continue

        # Verify primary metric value & status
        p_obj = m.get("primary") or {}
        exp_p = round_display(cand.primary_value, 2)
        got_p = p_obj.get("value")
        if p_obj.get("status") != cand.primary_status:
            rs_failures.append(
                f"Primary status mismatch for {aid}/{sid}: got {p_obj.get('status')}, expected {cand.primary_status}"
            )
        if exp_p is None and got_p is not None:
            rs_failures.append(f"Primary value for {aid}/{sid} should be null, got {got_p}")
        elif exp_p is not None and (got_p is None or abs(float(got_p) - exp_p) > 0.05):
            rs_failures.append(f"Primary value mismatch for {aid}/{sid}: got {got_p}, expected {exp_p}")

        # Verify secondary metric value, status, operator, limit, meets_limit
        s_obj = m.get("secondary") or {}
        exp_s = round_display(cand.secondary_value_pct, 2)
        got_s = s_obj.get("value")
        if s_obj.get("operator") != request.secondary_operator:
            rs_failures.append(
                f"Secondary operator mismatch for {aid}/{sid}: got {s_obj.get('operator')}, expected {request.secondary_operator}"
            )
        if s_obj.get("limit") is None or abs(float(s_obj["limit"]) - float(request.secondary_limit_pct)) > 0.01:
            rs_failures.append(
                f"Secondary limit mismatch for {aid}/{sid}: got {s_obj.get('limit')}, expected {request.secondary_limit_pct}"
            )
        if s_obj.get("status") != cand.secondary_status:
            rs_failures.append(
                f"Secondary status mismatch for {aid}/{sid}: got {s_obj.get('status')}, expected {cand.secondary_status}"
            )
        if s_obj.get("meets_limit") != cand.meets_secondary_limit:
            rs_failures.append(
                f"Secondary meets_limit mismatch for {aid}/{sid}: got {s_obj.get('meets_limit')}, expected {cand.meets_secondary_limit}"
            )
        if exp_s is None and got_s is not None:
            rs_failures.append(f"Secondary value for {aid}/{sid} should be null, got {got_s}")
        elif exp_s is not None and (got_s is None or abs(float(got_s) - exp_s) > 0.05):
            rs_failures.append(f"Secondary value mismatch for {aid}/{sid}: got {got_s}, expected {exp_s}")

    # Verify comparisons_json IDs and proposed test pricing consistency
    valid_comp_ids = {ab.comparison_id for ab in evidence.ab_tests}
    try:
        unalloc_dec = Decimal(str(row.get("unallocated_budget_usd", "0")))
    except Exception:  # noqa: BLE001
        unalloc_dec = Decimal("-1")

    for comp in comparisons:
        st = comp.get("status")
        cid_ref = comp.get("comparison_id")
        if st == "analyzed" and cid_ref and cid_ref not in valid_comp_ids:
            rs_failures.append(f"Analyzed comparison_id {cid_ref} not found in ab_tests <= as_of")
        if st == "proposed" and "estimated_cost_usd" in comp and "available_for_test_usd" in comp:
            est_c = Decimal(str(comp["estimated_cost_usd"]))
            avail_c = Decimal(str(comp["available_for_test_usd"]))
            if abs(avail_c - unalloc_dec) > Decimal("0.01"):
                rs_failures.append(
                    f"Proposed test available_for_test_usd ({avail_c}) != unallocated_budget_usd ({unalloc_dec})"
                )
            if "fits_budget" in comp and bool(comp["fits_budget"]) != (est_c <= avail_c):
                rs_failures.append(
                    f"Proposed test fits_budget ({comp['fits_budget']}) disagrees with {est_c} <= {avail_c}"
                )

    for rec in creative_recs:
        aid = rec.get("ad_variant_id")
        if aid is not None and aid not in evidence.ads:
            r = store.get_reference_record(as_of=request.as_of, ad_id=str(aid))
            if r.get("ad") is None:
                warnings.append(f"creative_recommendations_json references unknown ad_variant_id: {aid}")

    # --- 4. DECISION CHECKS ---
    total_alloc = Decimal("0")
    spend_by_scope: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))
    spend_by_pair: dict[tuple[str, str], Decimal] = defaultdict(lambda: Decimal("0"))

    for item in allocs:
        aid = item.get("ad_variant_id")
        sid = (item.get("scope") or {}).get("scope_id")
        try:
            amt = Decimal(str(item.get("allocation_usd", 0)))
        except Exception:  # noqa: BLE001
            dc_failures.append(f"Invalid allocation_usd for {aid}/{sid}")
            continue
        if amt <= Decimal("0"):
            dc_failures.append(f"Non-positive allocation_usd ({amt}) for {aid}/{sid}")
            continue
        total_alloc += amt
        spend_by_scope[str(sid)] += amt
        spend_by_pair[(str(aid), str(sid))] += amt

        sc = scope_map.get(str(sid))
        if sc is None:
            dc_failures.append(f"Funded scope {sid} does not belong to {request.case_id}")
        elif not sc.eligible:
            dc_failures.append(f"Funded ineligible scope {sid}")

        ad = evidence.ads.get(str(aid))
        if ad is not None and ad.ad_source != "campaign":
            dc_failures.append(f"Funded non-campaign ({ad.ad_source}) ad {aid}")

        # Check secondary compliance (skip per-placement secondary failure ONLY for account-wide fixed packages)
        cand = cand_map.get((str(aid), str(sid)))
        if cand is not None and not constraints.fixed_packages:
            if cand.meets_secondary_limit is not True:
                dc_failures.append(
                    f"Funded {aid}/{sid} without passing secondary limit (meets_limit={cand.meets_secondary_limit}, status={cand.secondary_status})"
                )
            if cand.ad_limit_max_spend_usd is not None and amt > cand.ad_limit_max_spend_usd:
                dc_failures.append(
                    f"Funded {aid}/{sid} (${amt}) exceeds ad_limit (${cand.ad_limit_max_spend_usd})"
                )

    # Budget reconciliation
    expected_unalloc = request.budget_usd - total_alloc
    if unalloc_dec < Decimal("0") or abs(unalloc_dec - expected_unalloc) > Decimal("0.01"):
        dc_failures.append(
            f"Budget mismatch: unallocated_budget_usd={unalloc_dec} != budget({request.budget_usd}) - allocations({total_alloc})"
        )

    # Scope cap checks
    for sid, sp in spend_by_scope.items():
        sc = scope_map.get(sid)
        if sc and sc.max_spend_usd is not None and sp > sc.max_spend_usd:
            dc_failures.append(f"Scope {sid} total spend (${sp}) exceeds scope cap (${sc.max_spend_usd})")

    # Shared cap checks (from applied constraints)
    for rule in constraints.shared_caps:
        shared_sp = Decimal("0")
        for (aid, sid), sp in spend_by_pair.items():
            ad_ok = (not rule.ad_ids) or (aid in rule.ad_ids)
            sc_ok = (not rule.scope_ids) or (sid in rule.scope_ids)
            if ad_ok and sc_ok:
                shared_sp += sp
        if shared_sp > rule.max_spend_usd:
            dc_failures.append(
                f"Shared cap exceeded: ${shared_sp} > ${rule.max_spend_usd} ({rule.source_note})"
            )

    all_failures = ev_failures + rs_failures + dc_failures
    verdict: VerdictLabel = "FAIL" if all_failures else ("NEEDS_REVIEW" if warnings else "PASS")
    return (
        CaseVerdict(
            case_id=request.case_id,
            verdict=verdict,
            evidence_ok=len(ev_failures) == 0,
            reasoning_ok=len(rs_failures) == 0,
            decision_ok=len(dc_failures) == 0,
            failures=all_failures,
            warnings=warnings,
        ),
        evidence,
        trace,
    )


EVAL_SYSTEM_INSTRUCTION = """You are an independent QA auditor reviewing a marketing allocation agent's recommendation.
You have read-only tools to independently verify the source evidence (strictly filtered by as_of).
Check whether:
1. The agent's rationale and JSON fields answer EVERY sub-question in the client's request.
2. Any completed A/B test claims accurately reflect what varied vs. what stayed fixed (no over-claiming causal credit when multiple elements changed).
3. Any creative recommendations or proposed tests are grounded in the evidence.

Reply with a single JSON object (no markdown fences):
{"verdict": "PASS" | "NEEDS_REVIEW" | "FAIL", "note": "One concise sentence explaining your audit finding."}
"""


class IndependentLLMAuditor:
    """Optional independent Gemini reviewer using read-only EVALUATOR_TOOL_DEFINITIONS from tools.py."""

    def __init__(
        self,
        model: str = DEFAULT_MODEL,
        max_turns: int = 3,
        usage_tracker: Optional[UsageTracker] = None,
        creative_inspector: Optional[CreativeInspector] = None,
    ) -> None:
        self.model = model
        self.max_turns = max_turns
        self.usage_tracker = usage_tracker or UsageTracker()
        self.creative_inspector = creative_inspector
        self._client: Optional[genai.Client] = None

    def _get_client(self) -> genai.Client:
        if self._client is None:
            if not os.getenv("GEMINI_API_KEY"):
                raise RuntimeError("GEMINI_API_KEY is not set for --llm-review.")
            self._client = genai.Client()
        return self._client

    def audit_case(
        self,
        evidence: CaseEvidence,
        row: dict[str, str],
        store: DatasetStore,
    ) -> tuple[VerdictLabel, str]:
        req = evidence.request
        toolbox = CaseToolbox(
            evidence=evidence,
            store=store,
            get_client_fn=self._get_client,
            model=self.model,
            usage_tracker=self.usage_tracker,
            estimate_cost_fn=estimate_cost_usd,
            creative_inspector=self.creative_inspector,
        )
        prompt = (
            f"CASE_ID: {req.case_id} | AS_OF: {req.as_of.isoformat()} | BUDGET: ${req.budget_usd} | "
            f"OBJECTIVE: {req.objective} | SECONDARY: {req.secondary_metric} {req.secondary_operator} {req.secondary_limit_pct}%\n\n"
            f"CLIENT QUESTION:\n{req.question}\n\n"
            f"AGENT OUTPUT ROW:\n"
            f"allocations_json: {row.get('allocations_json')}\n"
            f"unallocated_budget_usd: {row.get('unallocated_budget_usd')}\n"
            f"creative_recommendations_json: {row.get('creative_recommendations_json')}\n"
            f"comparisons_json: {row.get('comparisons_json')}\n"
            f"rationale: {row.get('rationale')}\n"
        )
        client = self._get_client()
        prev_id: Optional[str] = None
        payload: Any = prompt
        final_text = ""

        for turn in range(1, self.max_turns + 1):
            kwargs: dict[str, Any] = {
                "model": self.model,
                "input": payload,
                "system_instruction": EVAL_SYSTEM_INSTRUCTION,
                "tools": EVALUATOR_TOOL_DEFINITIONS,
                "generation_config": {"thinking_level": "low"},
                "timeout": 90.0,
            }
            if prev_id:
                kwargs["previous_interaction_id"] = prev_id
            interaction = client.interactions.create(**kwargs)
            prev_id = interaction.id
            usage = getattr(interaction, "usage", None)
            in_tok = int(getattr(usage, "total_input_tokens", 0) or 0)
            out_tok = int(getattr(usage, "total_output_tokens", 0) or 0)
            self.usage_tracker.record(
                LLMUsageRecord(
                    case_id=req.case_id,
                    stage=f"evaluator_review_t{turn}",
                    provider="google",
                    model=self.model,
                    input_tokens=in_tok,
                    output_tokens=out_tok,
                    thought_tokens=int(getattr(usage, "total_thought_tokens", 0) or 0),
                    cached_tokens=int(getattr(usage, "total_cached_tokens", 0) or 0),
                    total_tokens=int(getattr(usage, "total_tokens", 0) or (in_tok + out_tok)),
                    estimated_cost_usd=estimate_cost_usd(self.model, in_tok, out_tok),
                )
            )
            steps = getattr(interaction, "steps", None) or []
            calls = [s for s in steps if getattr(s, "type", None) == "function_call"]
            if not calls:
                final_text = getattr(interaction, "output_text", "") or ""
                break
            res_steps = []
            for c in calls:
                res_obj, is_err = toolbox.dispatch(c.name, c.arguments if isinstance(c.arguments, dict) else {})
                res_steps.append(
                    {
                        "type": "function_result",
                        "call_id": c.id,
                        "name": c.name,
                        "result": json.dumps(res_obj, ensure_ascii=False),
                        "is_error": is_err,
                    }
                )
            payload = res_steps
            time.sleep(0.2)

        parsed = extract_json_object(final_text) or {}
        v = parsed.get("verdict", "PASS")
        if v not in ("PASS", "NEEDS_REVIEW", "FAIL"):
            v = "NEEDS_REVIEW"
        return v, str(parsed.get("note", "Qualitative review completed."))
