"""Independent Evidence, Reasoning, and Decision checks + standalone reference solver."""

from __future__ import annotations

import json
import os
import re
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
from measurement.reconciler import classify_ad_limits, round_display
from models import (
    AdLimitRecord,
    AllocationConstraints,
    Candidate,
    CaseEvidence,
    LLMUsageRecord,
    MarketingRequest,
)
from tools import CaseToolbox, EVALUATOR_TOOL_DEFINITIONS

load_dotenv()

VerdictLabel = Literal["PASS", "NEEDS_REVIEW", "FAIL"]

INTERNAL_TOOL_LABELS = (
    "reconciled_candidates",
    "reconciled candidates",
    "compute_allocation_plan",
    "inspect_creative",
    "get_ab_comparisons",
    "get_reference_record",
    "price_proposed_test",
    "ad_limits",
)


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
    """Verify cited source_ids exist by as_of, fail on post-cutoff leaks and internal tool names."""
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
        low = sid.lower()
        if any(lbl in low for lbl in INTERNAL_TOOL_LABELS) or "," in sid:
            failures.append(f"Invalid non-record source_id in evidence_refs_json: {sid}")
            continue
        if sid in excluded_ids:
            failures.append(f"Post-cutoff record leaked into evidence_refs_json: {sid}")
            continue
        if sid in valid_ids:
            continue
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


def _independent_single_booking_check(
    evidence: CaseEvidence,
    candidates: list[Candidate],
    spend_by_pair: dict[tuple[str, str], Decimal],
) -> list[str]:
    """Standalone evaluator solver for 'Round the projected count down' single-booking cases.

    Does NOT call build_plan(); computes floor(quote * outcomes / spend) directly from SQLite records.
    """
    req = evidence.request
    if "round the projected count down" not in req.question.lower():
        return []

    limits_by_pair: dict[tuple[str, str], list[AdLimitRecord]] = defaultdict(list)
    for lim in evidence.ad_limits:
        limits_by_pair[(lim.scope_id, lim.ad_id)].append(lim)

    feasible_quotes: dict[tuple[str, str], tuple[Decimal, Decimal]] = {}
    for c in candidates:
        if not c.fundable or c.total_spend_usd <= Decimal("0") or c.qualifying_outcomes is None:
            continue
        gov, _, _ = classify_ad_limits(limits_by_pair.get((c.scope_id, c.ad_id), []), req.decision_deadline)
        quote = gov.max_spend_usd if (gov and gov.max_spend_usd and gov.max_spend_usd > 0) else c.effective_cap_usd
        if quote is None or quote <= Decimal("0") or quote > req.budget_usd:
            continue
        proj = (quote * Decimal(c.qualifying_outcomes)) // c.total_spend_usd
        feasible_quotes[(c.ad_id, c.scope_id)] = (quote, proj)

    failures: list[str] = []
    if not feasible_quotes:
        if spend_by_pair:
            failures.append("Single-booking case funded an option when no feasible signed quote exists")
        return failures

    if len(spend_by_pair) != 1:
        failures.append(
            f"Single-booking case must fund exactly 1 full signed quote, got {len(spend_by_pair)} placements"
        )
        return failures

    (chosen_pair, chosen_amt) = next(iter(spend_by_pair.items()))
    if chosen_pair not in feasible_quotes:
        failures.append(f"Funded {chosen_pair} is not a feasible signed quote")
        return failures

    expected_quote, chosen_proj = feasible_quotes[chosen_pair]
    if chosen_amt != expected_quote:
        failures.append(
            f"Single-booking quote amount mismatch for {chosen_pair}: funded ${chosen_amt}, signed quote is ${expected_quote}"
        )

    best_proj = max(proj for _, proj in feasible_quotes.values())
    if chosen_proj < best_proj:
        best_opts = [
            f"{p[0]}/{p[1]} (${q} -> {pr})"
            for p, (q, pr) in feasible_quotes.items()
            if pr == best_proj
        ]
        failures.append(
            f"Suboptimal single-booking choice: funded {chosen_pair} (projected {chosen_proj}) < optimum {best_proj} ({', '.join(best_opts)})"
        )
    return failures


def _extract_expected_test_cost(combined_text: str) -> Optional[Decimal]:
    low = combined_text.lower()
    m_arm = re.search(
        r"\$(\d+(?:\.\d+)?)\s*(?:per arm|for each arm|each arm|per variant|a arm)",
        low,
    )
    if not m_arm:
        m_arm = re.search(r"two\s+\$(\d+(?:\.\d+)?)\s*arms?", low)
    if not m_arm:
        return None
    arm_c = Decimal(m_arm.group(1))
    m_fee = re.search(r"\$(\d+(?:\.\d+)?)\s*(?:setup|one-time|fee|creative|production|once)", low)
    if not m_fee:
        m_fee = re.search(r"(?:setup|fee|readout setup)\s+(?:is|of)\s+\$(\d+(?:\.\d+)?)", low)
    fee_c = Decimal(m_fee.group(1)) if m_fee else Decimal("0")
    return Decimal("2") * arm_c + fee_c


def _validate_proposed_comparison(
    comp: dict[str, Any],
    unalloc_dec: Decimal,
    combined_pricing_text: str,
) -> list[str]:
    errs: list[str] = []
    arms = comp.get("arms")
    varied = comp.get("varied")
    held = comp.get("held_fixed")
    rule = comp.get("decision_rule")

    if not isinstance(arms, list) or len(arms) < 2:
        errs.append("Proposed comparison missing at least 2 arms")
    if not isinstance(varied, list) or len(varied) < 1:
        errs.append("Proposed comparison missing varied element(s)")
    if not isinstance(held, list) or len(held) < 1:
        errs.append("Proposed comparison missing held_fixed condition(s)")
    if not isinstance(rule, str) or not rule.strip():
        errs.append("Proposed comparison missing decision_rule")

    exp_cost = _extract_expected_test_cost(combined_pricing_text)
    if exp_cost is not None:
        if "estimated_cost_usd" not in comp or "available_for_test_usd" not in comp or "fits_budget" not in comp:
            errs.append("Request/limits give test prices but proposed comparison omits estimated_cost_usd/available_for_test_usd/fits_budget")

    if "estimated_cost_usd" in comp and "available_for_test_usd" in comp:
        try:
            est_c = Decimal(str(comp["estimated_cost_usd"]))
            avail_c = Decimal(str(comp["available_for_test_usd"]))
            if exp_cost is not None and abs(est_c - exp_cost) > Decimal("0.01"):
                errs.append(
                    f"Proposed test estimated_cost_usd ({est_c}) != independently computed cost ({exp_cost})"
                )
            if abs(avail_c - unalloc_dec) > Decimal("0.01"):
                errs.append(
                    f"Proposed test available_for_test_usd ({avail_c}) != unallocated_budget_usd ({unalloc_dec})"
                )
            if "fits_budget" in comp and bool(comp["fits_budget"]) != (est_c <= avail_c):
                errs.append(
                    f"Proposed test fits_budget ({comp['fits_budget']}) disagrees with {est_c} <= {avail_c}"
                )
        except Exception:  # noqa: BLE001
            errs.append("Invalid numeric values in proposed comparison pricing fields")
    return errs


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

    evidence = store.fetch_case_evidence(request)
    trace = _load_trace(trace_dir, request.case_id)

    constraints = AllocationConstraints()
    if trace and isinstance(trace.get("applied_constraints"), dict) and trace["applied_constraints"]:
        try:
            constraints = AllocationConstraints.model_validate(trace["applied_constraints"])
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"Could not parse applied_constraints from trace: {exc}")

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

    for ex in evidence.excluded_records:
        if ex.table in ("outcome_reports", "secondary_reports") and ex.record_id in str(metrics):
            ev_failures.append(f"Post-cutoff report {ex.record_id} referenced in decision_metrics_json")

    # --- 3. REASONING CHECKS ---
    if not rationale:
        rs_failures.append("rationale is empty")

    metric_pairs: set[tuple[str, str]] = set()
    for m in metrics:
        aid = m.get("ad_variant_id")
        sid = (m.get("scope") or {}).get("scope_id")
        if aid and sid:
            metric_pairs.add((str(aid), str(sid)))
        cand = cand_map.get((aid, sid))
        if cand is None:
            warnings.append(f"decision_metrics_json entry ({aid}, {sid}) not in case deliveries")
            continue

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

    # Verify comparisons_json completeness, analyzed IDs, and required follow-ups
    valid_comp_ids = {ab.comparison_id for ab in evidence.ab_tests}
    try:
        unalloc_dec = Decimal(str(row.get("unallocated_budget_usd", "0")))
    except Exception:  # noqa: BLE001
        unalloc_dec = Decimal("-1")

    combined_pricing_text = request.question + "\n" + "\n".join(
        (lim.reason or "") for lim in evidence.ad_limits
    )
    has_proposed = False
    present_analyzed: set[str] = set()
    for comp in comparisons:
        st = comp.get("status")
        cid_ref = comp.get("comparison_id")
        if st == "analyzed":
            if cid_ref:
                present_analyzed.add(str(cid_ref))
            if cid_ref and cid_ref not in valid_comp_ids:
                rs_failures.append(f"Analyzed comparison_id {cid_ref} not found in ab_tests <= as_of")
        elif st == "proposed":
            has_proposed = True
            rs_failures.extend(_validate_proposed_comparison(comp, unalloc_dec, combined_pricing_text))

    for ab_cid in sorted(valid_comp_ids):
        if ab_cid not in present_analyzed:
            rs_failures.append(f"Completed comparison {ab_cid} available by as_of is missing from comparisons_json")

    needs_proposed = (
        "propose one follow-up" in request.question.lower()
        or _extract_expected_test_cost(combined_pricing_text) is not None
    )
    if needs_proposed and not has_proposed:
        rs_failures.append("Request asks for a follow-up/priced test but comparisons_json has no proposed entry")

    for rec in creative_recs:
        aid = rec.get("ad_variant_id")
        if isinstance(aid, str) and aid.strip().lower() in ("null", "none", ""):
            rs_failures.append(f"creative_recommendations_json uses literal string '{aid}' instead of JSON null")
        elif aid is not None and aid not in evidence.ads:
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

    # Require every funded pair to be a valid campaign ad in an eligible scope, with metrics reported
    is_single_booking = "round the projected count down" in request.question.lower()
    for (aid, sid), pair_amt in spend_by_pair.items():
        if (aid, sid) not in metric_pairs:
            rs_failures.append(f"Funded placement ({aid}, {sid}) missing from decision_metrics_json")

        sc = scope_map.get(sid)
        if sc is None:
            dc_failures.append(f"Funded scope {sid} does not belong to {request.case_id}")
        elif not sc.eligible:
            dc_failures.append(f"Funded ineligible scope {sid}")

        ad = evidence.ads.get(aid)
        if ad is None:
            dc_failures.append(f"Funded ad_variant_id {aid} does not exist in case deliveries/ads")
        elif ad.ad_source != "campaign":
            dc_failures.append(f"Funded non-campaign ({ad.ad_source}) ad {aid}")

        cand = cand_map.get((aid, sid))
        if cand is None:
            dc_failures.append(f"Funded pair ({aid}, {sid}) has no delivery evidence in {request.case_id}")
        else:
            # Fail immediately if this placement was explicitly excluded (e.g. creative disapproval on case_71)
            for ex in constraints.excluded_placements:
                if ex.ad_id == aid and (ex.scope_id is None or ex.scope_id == sid):
                    dc_failures.append(
                        f"Funded explicitly excluded placement ({aid}, {sid}): {ex.reason}"
                    )
            if not constraints.fixed_packages or is_single_booking:
                if cand.meets_secondary_limit is not True:
                    dc_failures.append(
                        f"Funded {aid}/{sid} without passing secondary limit (meets_limit={cand.meets_secondary_limit}, status={cand.secondary_status})"
                    )
                if cand.ad_limit_max_spend_usd is not None and pair_amt > cand.ad_limit_max_spend_usd:
                    dc_failures.append(
                        f"Funded {aid}/{sid} (${pair_amt}) exceeds ad_limit (${cand.ad_limit_max_spend_usd})"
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

    # Shared cap checks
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

    # Standalone single-booking objective & exact-quote verification
    dc_failures.extend(_independent_single_booking_check(evidence, candidates, spend_by_pair))

    # Standalone divisible-case objective optimality check (does NOT call build_plan)
    if not constraints.fixed_packages and not is_single_booking:
        fundable = [
            c
            for c in candidates
            if c.fundable
            and c.primary_value is not None
            and (request.objective != "net_value" or c.primary_value > Decimal("0"))
        ]
        if fundable and not spend_by_pair:
            dc_failures.append(
                f"Withheld full budget (${request.budget_usd}) despite {len(fundable)} fundable option(s)"
            )
        elif fundable and spend_by_pair:
            def _opt_key(c: Candidate) -> Decimal:
                assert c.primary_value is not None
                if request.objective == "cost_per_outcome":
                    return -c.primary_value  # higher is better -> lower cost
                if request.objective == "net_value":
                    return c.net_value_per_dollar if c.net_value_per_dollar is not None else c.primary_value
                return c.primary_value

            # Compute independent greedy optimum spend & objective score
            sc_rem: dict[str, Optional[Decimal]] = {s.scope_id: s.max_spend_usd for s in evidence.scopes}
            sh_rem = [r.max_spend_usd for r in constraints.shared_caps]
            rem_b = request.budget_usd
            opt_pairs: dict[tuple[str, str], Decimal] = defaultdict(lambda: Decimal("0"))
            for c in sorted(fundable, key=_opt_key, reverse=True):
                if rem_b <= Decimal("0"):
                    break
                lims = [rem_b]
                if sc_rem.get(c.scope_id) is not None:
                    lims.append(sc_rem[c.scope_id])  # type: ignore[arg-type]
                if c.ad_limit_max_spend_usd is not None:
                    lims.append(c.ad_limit_max_spend_usd)
                m_sh = [
                    i
                    for i, r in enumerate(constraints.shared_caps)
                    if ((not r.ad_ids) or (c.ad_id in r.ad_ids))
                    and ((not r.scope_ids) or (c.scope_id in r.scope_ids))
                ]
                for i in m_sh:
                    lims.append(sh_rem[i])
                a = min(lims)
                if a <= Decimal("0"):
                    continue
                opt_pairs[(c.ad_id, c.scope_id)] += a
                rem_b -= a
                if sc_rem.get(c.scope_id) is not None:
                    sc_rem[c.scope_id] = sc_rem[c.scope_id] - a  # type: ignore[operator]
                for i in m_sh:
                    sh_rem[i] -= a
                if constraints.max_single_block_only:
                    break

            def _plan_obj_score(pairs: dict[tuple[str, str], Decimal]) -> Decimal:
                score = Decimal("0")
                for p, amt in pairs.items():
                    c = cand_map.get(p)
                    if c and c.primary_value is not None:
                        if request.objective == "cost_per_outcome" and c.primary_value > 0:
                            score += amt / c.primary_value  # expected outcomes per dollar
                        elif request.objective == "net_value":
                            eff = c.net_value_per_dollar if c.net_value_per_dollar is not None else Decimal("0")
                            score += amt * eff
                        else:
                            score += c.primary_value
                return score

            opt_score = _plan_obj_score(opt_pairs)
            got_score = _plan_obj_score(spend_by_pair)
            if opt_score > Decimal("0") and got_score + Decimal("0.01") < opt_score:
                dc_failures.append(
                    f"Suboptimal {request.objective} allocation: score {got_score:.2f} < independent optimum {opt_score:.2f}"
                )

    # Standalone check for trace-reported fixed packages (non-single-booking, e.g. case_293):
    # Verify exact sum of chosen non-conflicting package legs and combined secondary rate
    if constraints.fixed_packages and not is_single_booking:
        opts = constraints.fixed_packages
        n = len(opts)
        matched_valid = False
        best_feasible_obj: Optional[Decimal] = None
        chosen_obj: Optional[Decimal] = None
        for mask in range(1 << n):
            sub = [opts[i] for i in range(n) if (mask >> i) & 1]
            names = {o.option_name for o in sub}
            if any(any(cf in names for cf in o.conflicts_with) for o in sub):
                continue
            sub_pairs: dict[tuple[str, str], Decimal] = defaultdict(lambda: Decimal("0"))
            sub_spend = Decimal("0")
            sub_out = Decimal("0")
            sub_snum = Decimal("0")
            sub_sden = Decimal("0")
            for o in sub:
                for lg in o.legs:
                    sub_pairs[(lg.ad_id, lg.scope_id)] += lg.spend_usd
                    sub_spend += lg.spend_usd
                    sub_out += lg.expected_outcomes
                    sub_snum += lg.expected_sec_numerator
                    sub_sden += lg.expected_sec_denominator
            if sub_spend > request.budget_usd:
                continue
            if sub and sub_sden > Decimal("0"):
                comb = (Decimal(100) * sub_snum) / sub_sden
                if request.secondary_operator == "<=" and comb > request.secondary_limit_pct:
                    continue
                if request.secondary_operator == ">=" and comb < request.secondary_limit_pct:
                    continue
            if best_feasible_obj is None or sub_out > best_feasible_obj:
                best_feasible_obj = sub_out
            if dict(sub_pairs) == dict(spend_by_pair):
                matched_valid = True
                chosen_obj = sub_out
        if not matched_valid:
            dc_failures.append("Emitted allocations do not match any valid non-conflicting fixed package subset")
        elif (
            request.objective == "max_confirmed_outcomes"
            and best_feasible_obj is not None
            and chosen_obj is not None
            and chosen_obj < best_feasible_obj
        ):
            dc_failures.append(
                f"Suboptimal fixed-package selection: projected {chosen_obj} < optimum {best_feasible_obj}"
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
