"""Local zero-API regression tests covering all AUDIT_FINDINGS.md checks and probes."""

from __future__ import annotations

import csv
import json
import sys
import unittest
from pathlib import Path
from typing import Any

CODE_DIR = Path(__file__).resolve().parent
REPO_ROOT = CODE_DIR.parent
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

from agent import AllocationAgent
from creative import (
    check_deterministic_creative_eligibility,
    parse_inspection_verdict,
    verify_trace_visual_inspection,
)
from evaluation.checks import (
    _extract_expected_test_schedule,
    evaluate_case_deterministic,
)
from evidence import DatasetStore, load_requests
from models import AllocationConstraints
from tools import CaseToolbox


class AuditRegressionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.store = DatasetStore(REPO_ROOT / "dataset")
        cls.reqs = {
            r.case_id: r
            for r in load_requests(REPO_ROOT / "dataset" / "marketing_requests.csv")
        }
        with open(REPO_ROOT / "output.csv", encoding="utf-8") as f:
            cls.rows = {r["case_id"]: r for r in csv.DictReader(f)}
        cls.trace_dir = CODE_DIR / "traces" / "scored_run"

    @classmethod
    def tearDownClass(cls) -> None:
        cls.store.close()

    def test_deterministic_creative_eligibility_copy_and_duration(self) -> None:
        # case_455: Telugu body copy required -> ad_216 (English) fails, ad_217 (Telugu) passes
        ev455 = self.store.fetch_case_evidence(self.reqs["case_455"])
        e216 = check_deterministic_creative_eligibility(ev455, "ad_216", ev455.deliveries[0].scope_id)
        e217 = check_deterministic_creative_eligibility(ev455, "ad_217", ev455.deliveries[0].scope_id)
        self.assertFalse(e216.deterministic_pass)
        self.assertIn("telugu", (e216.deterministic_failure or "").lower())
        self.assertTrue(e217.deterministic_pass)
        self.assertFalse(e217.requires_visual_inspection)

        # case_249: max 4-second video slot -> ad_193 (10.005s) fails, ad_192 (3.9s) passes duration check
        ev249 = self.store.fetch_case_evidence(self.reqs["case_249"])
        sid249 = ev249.deliveries[0].scope_id
        e193 = check_deterministic_creative_eligibility(ev249, "ad_193", sid249)
        e192 = check_deterministic_creative_eligibility(ev249, "ad_192", sid249)
        self.assertFalse(e193.deterministic_pass)
        self.assertIn("exceeds maximum 4-second", e193.deterministic_failure or "")
        self.assertTrue(e192.deterministic_pass)

        # Single-booking quote cases (e.g. case_54) must NOT trigger creative visual gate
        ev54 = self.store.fetch_case_evidence(self.reqs["case_54"])
        for d in ev54.deliveries:
            el = check_deterministic_creative_eligibility(ev54, d.ad_id, d.scope_id)
            self.assertTrue(el.deterministic_pass)
            self.assertFalse(el.requires_visual_inspection)

    def test_evaluator_fails_submitted_disqualified_creative_and_passes_eligible_copy(self) -> None:
        # Submitted case_455 (now funds ad_217 Telugu) must PASS
        v_good, _, _ = evaluate_case_deterministic(
            self.reqs["case_455"], self.rows["case_455"], self.store, trace_dir=self.trace_dir
        )
        self.assertEqual(v_good.verdict, "PASS", f"Unexpected failures: {v_good.failures}")

        # Mutating case_455 back to ad_216 (English) must FAIL as creatively disqualified
        row_bad = dict(self.rows["case_455"])
        allocs = json.loads(row_bad["allocations_json"])
        allocs[0]["ad_variant_id"] = "ad_216"
        row_bad["allocations_json"] = json.dumps(allocs)
        v_bad, _, _ = evaluate_case_deterministic(
            self.reqs["case_455"], row_bad, self.store, trace_dir=self.trace_dir
        )
        self.assertEqual(v_bad.verdict, "FAIL")
        self.assertTrue(any("disqualified" in f.lower() for f in v_bad.failures))

        # Submitted case_249 (now funds ad_192 3.9s) must PASS
        v249_good, _, _ = evaluate_case_deterministic(
            self.reqs["case_249"], self.rows["case_249"], self.store, trace_dir=self.trace_dir
        )
        self.assertEqual(v249_good.verdict, "PASS", f"Unexpected failures: {v249_good.failures}")

        # Mutating case_249 back to ad_193 (10.005s > 4s) must FAIL
        row249_bad = dict(self.rows["case_249"])
        a249 = json.loads(row249_bad["allocations_json"])
        a249[0]["ad_variant_id"] = "ad_193"
        row249_bad["allocations_json"] = json.dumps(a249)
        v249_bad, _, _ = evaluate_case_deterministic(
            self.reqs["case_249"], row249_bad, self.store, trace_dir=self.trace_dir
        )
        self.assertEqual(v249_bad.verdict, "FAIL")
        self.assertTrue(any("4-second" in f for f in v249_bad.failures))

    def test_toolbox_gates_uninspected_visual_and_withholds_unsupported_spend(self) -> None:
        # case_93 requires visual inspection (dark vs silver device hero)
        ev93 = self.store.fetch_case_evidence(self.reqs["case_93"])
        tb = CaseToolbox(ev93, self.store)
        res = tb.compute_allocation_plan({})
        self.assertEqual(res.get("status"), "visual_inspection_required")
        self.assertEqual(len(res.get("uninspected_candidates", [])), 2)

        # Fallback gate with withhold_uninspected=True must exclude uninspected placements
        constraints = AllocationConstraints()
        tb._apply_creative_eligibility_gates(constraints, withhold_uninspected=True)
        excluded_ads = {e.ad_id for e in constraints.excluded_placements}
        self.assertIn("ad_214", excluded_ads)
        self.assertIn("ad_215", excluded_ads)

        # Once inspected with COMPLIANT for ad_214 and NON_COMPLIANT for ad_215, plan funds ad_214
        tb.inspected_results["ad_214"].append(
            {"status": "inspected", "visual_observation": "Dark device hero.\nVERDICT: COMPLIANT", "meets_requirement": True}
        )
        tb.inspected_results["ad_215"].append(
            {"status": "inspected", "visual_observation": "Silver device.\nVERDICT: NON_COMPLIANT", "meets_requirement": False}
        )
        res_ok = tb.compute_allocation_plan({})
        self.assertIn("allocations", res_ok)
        self.assertEqual(len(res_ok["allocations"]), 1)
        self.assertEqual(res_ok["allocations"][0]["ad_variant_id"], "ad_214")

    def test_video_window_clamping_and_trace_inspection_verification(self) -> None:
        ev71 = self.store.fetch_case_evidence(self.reqs["case_71"])
        sid71 = ev71.deliveries[0].scope_id
        # Unbounded inspection on windowed video must NOT count as in-window
        ok_unb, _, _ = verify_trace_visual_inspection(
            ev71,
            [{"tool_name": "inspect_creative", "is_error": False, "arguments": {"ad_id": "ad_200"}, "result_summary": {"status": "inspected", "visual_observation": "VERDICT: COMPLIANT"}}],
            "ad_200",
            sid71,
        )
        self.assertFalse(ok_unb)
        # In-window inspection for ad_200 (400-4400 ms) must count and parse COMPLIANT
        ok_win, verd, _ = verify_trace_visual_inspection(
            ev71,
            [{"tool_name": "inspect_creative", "is_error": False, "arguments": {"ad_id": "ad_200", "start_ms": 400, "end_ms": 4400}, "result_summary": {"status": "inspected", "window_ms": [400, 4400], "visual_observation": "Runner forward.\nVERDICT: COMPLIANT"}}],
            "ad_200",
            sid71,
        )
        self.assertTrue(ok_win)
        self.assertIs(verd, True)
        self.assertIs(parse_inspection_verdict({"visual_observation": "VERDICT: NON_COMPLIANT"}), False)

    def test_case_126_minimal_analyzed_comparison_fails(self) -> None:
        row = dict(self.rows["case_126"])
        comps = json.loads(row["comparisons_json"])
        for c in comps:
            if c.get("status") == "analyzed":
                cid = c["comparison_id"]
                c.clear()
                c["status"] = "analyzed"
                c["comparison_id"] = cid
        row["comparisons_json"] = json.dumps(comps)
        v, _, _ = evaluate_case_deterministic(
            self.reqs["case_126"], row, self.store, trace_dir=self.trace_dir
        )
        self.assertEqual(v.verdict, "FAIL")
        self.assertTrue(any("Analyzed comparison" in f for f in v.failures))

    def test_case_50_and_459_fits_deadline_recomputation(self) -> None:
        # case_50: Jan 28 + 1 delivery + 2 review = Jan 31 <= Jan 31 -> True
        ev50 = self.store.fetch_case_evidence(self.reqs["case_50"])
        sched50 = _extract_expected_test_schedule(self.reqs["case_50"], ev50)
        self.assertIsNotNone(sched50)
        assert sched50 is not None
        self.assertTrue(sched50["fits_deadline"])
        self.assertEqual(sched50["ready_date"], "2026-01-31")

        # Flipping only fits_deadline to False in case_50 must FAIL
        row50 = dict(self.rows["case_50"])
        comps50 = json.loads(row50["comparisons_json"])
        for c in comps50:
            if c.get("status") == "proposed":
                c["fits_deadline"] = False
        row50["comparisons_json"] = json.dumps(comps50)
        v50, _, _ = evaluate_case_deterministic(
            self.reqs["case_50"], row50, self.store, trace_dir=self.trace_dir
        )
        self.assertEqual(v50.verdict, "FAIL")
        self.assertTrue(any("fits_deadline" in f for f in v50.failures))

        # case_459: Accelerated has 13 available < 16 needed, Standard finishes Feb 26 > Feb 25 -> False
        ev459 = self.store.fetch_case_evidence(self.reqs["case_459"])
        sched459 = _extract_expected_test_schedule(self.reqs["case_459"], ev459)
        self.assertIsNotNone(sched459)
        assert sched459 is not None
        self.assertFalse(sched459["fits_deadline"])

        # case_426: starts Dec 11 + 1 + 2 = Dec 14 > Dec 13 -> False
        ev426 = self.store.fetch_case_evidence(self.reqs["case_426"])
        sched426 = _extract_expected_test_schedule(self.reqs["case_426"], ev426)
        self.assertIsNotNone(sched426)
        assert sched426 is not None
        self.assertFalse(sched426["fits_deadline"])

    def test_agent_extra_evidence_refs_without_ab_tests_and_none_parsed(self) -> None:
        # Verify agent.py handles extra_evidence_refs even when evidence.ab_tests is empty,
        # and does not crash when parsed is None on a case with ab_tests.
        class _DummyInteraction:
            id = "dummy_1"
            steps: list[Any] = []
            usage = None

            def __init__(self, text: str) -> None:
                self.output_text = text

        # Case without ab_tests (case_36) returning valid JSON with extra_evidence_refs
        ev36 = self.store.fetch_case_evidence(self.reqs["case_36"])
        self.assertEqual(len(ev36.ab_tests), 0)
        agent = AllocationAgent()
        extra_sid = ev36.scopes[0].scope_id
        agent._call_interaction = lambda **kw: _DummyInteraction(  # type: ignore[method-assign]
            json.dumps(
                {
                    "rationale": "Test rationale.",
                    "creative_recommendations": [],
                    "comparisons": [],
                    "extra_evidence_refs": [{"source_id": extra_sid, "detail": "Scope eligibility verified."}],
                }
            )
        )
        _, _, plan36, _, _ = agent.run_case(ev36, self.store)
        self.assertIn(extra_sid, {r.source_id for r in plan36.evidence_refs})

        # Case with ab_tests (case_71) returning unparseable text (parsed is None) -> must not raise
        ev71 = self.store.fetch_case_evidence(self.reqs["case_71"])
        self.assertGreater(len(ev71.ab_tests), 0)
        agent2 = AllocationAgent()
        agent2._call_interaction = lambda **kw: _DummyInteraction("not valid json at all")  # type: ignore[method-assign]
        _, _, plan71, _, _ = agent2.run_case(ev71, self.store)
        # Must withhold unsupported spend because visually-gated candidates were not inspected
        self.assertEqual(len(plan71.allocations), 0)
        self.assertGreaterEqual(len(plan71.comparisons), 1)

    def test_prior_negative_probes_still_fail(self) -> None:
        # 1. Unknown ad in case_36
        r36 = dict(self.rows["case_36"])
        a36 = json.loads(r36["allocations_json"])
        a36[0]["ad_variant_id"] = "ad_missing"
        r36["allocations_json"] = json.dumps(a36)
        v36, _, _ = evaluate_case_deterministic(self.reqs["case_36"], r36, self.store, trace_dir=self.trace_dir)
        self.assertEqual(v36.verdict, "FAIL")

        # 2. Partial quote in case_63 ($130.99 instead of $131)
        r63 = dict(self.rows["case_63"])
        a63 = json.loads(r63["allocations_json"])
        a63[0]["allocation_usd"] = 130.99
        r63["allocations_json"] = json.dumps(a63)
        r63["unallocated_budget_usd"] = "14.01"
        v63, _, _ = evaluate_case_deterministic(self.reqs["case_63"], r63, self.store, trace_dir=self.trace_dir)
        self.assertEqual(v63.verdict, "FAIL")

        # 3. Single-booking baseline (all 10 cases pass deterministic evaluator)
        for cid in ("case_54", "case_63", "case_197", "case_247", "case_307", "case_308", "case_440", "case_477", "case_520", "case_586"):
            v, _, _ = evaluate_case_deterministic(self.reqs[cid], self.rows[cid], self.store, trace_dir=self.trace_dir)
            self.assertEqual(v.verdict, "PASS", f"{cid} unexpectedly failed: {v.failures}")

    def test_uncertain_visual_verdicts_withhold_spend_and_fabricated_ab_fails(self) -> None:
        # 1. Two VERDICT: UNCERTAIN observations on case_93 must NOT fund the silver phone
        ev93 = self.store.fetch_case_evidence(self.reqs["case_93"])
        tb = CaseToolbox(ev93, self.store)
        tb.inspected_results["ad_214"].append(
            {"status": "inspected", "visual_observation": "Blurry.\nVERDICT: UNCERTAIN"}
        )
        tb.inspected_results["ad_215"].append(
            {"status": "inspected", "visual_observation": "Blurry.\nVERDICT: UNCERTAIN"}
        )
        res = tb.compute_allocation_plan({})
        self.assertEqual(res.get("allocations"), [])

        # 2. case_126 fabricated nonexistent ad IDs + 999999 outcomes must FAIL,
        #    AND valid arm IDs with fabricated 999 outcomes must ALSO FAIL (no 4-digit blind spot)
        r126 = dict(self.rows["case_126"])
        c126 = json.loads(r126["comparisons_json"])
        for c in c126:
            if c.get("status") == "analyzed":
                c["arms"] = ["ad_9991", "ad_9992"]
                c["finding"] = "ad_9991 delivered 999999 outcomes vs ad_9992."
        r126["comparisons_json"] = json.dumps(c126)
        v126, _, _ = evaluate_case_deterministic(self.reqs["case_126"], r126, self.store, trace_dir=self.trace_dir)
        self.assertEqual(v126.verdict, "FAIL")

        r126_999 = dict(self.rows["case_126"])
        c126_999 = json.loads(r126_999["comparisons_json"])
        for c in c126_999:
            if c.get("status") == "analyzed":
                c["finding"] = f"{c['arms'][0]} delivered 999 outcomes vs {c['arms'][1]}."
        r126_999["comparisons_json"] = json.dumps(c126_999)
        v126_999, _, _ = evaluate_case_deterministic(self.reqs["case_126"], r126_999, self.store, trace_dir=self.trace_dir)
        self.assertEqual(v126_999.verdict, "FAIL")
        self.assertTrue(any("999" in f for f in v126_999.failures))

        # Valid arm IDs with fabricated $999.99 per outcome OR "cost per outcome of $999.99" must ALSO FAIL
        for cpo_text in (
            "{a0} cost $999.99 per outcome vs {a1} at $999.99 per outcome.",
            "{a0} had a cost per outcome of $999.99 vs {a1} with cost per outcome of $999.99.",
        ):
            r126_cpo = dict(self.rows["case_126"])
            c126_cpo = json.loads(r126_cpo["comparisons_json"])
            for c in c126_cpo:
                if c.get("status") == "analyzed":
                    c["finding"] = cpo_text.format(a0=c["arms"][0], a1=c["arms"][1])
            r126_cpo["comparisons_json"] = json.dumps(c126_cpo)
            v126_cpo, _, _ = evaluate_case_deterministic(self.reqs["case_126"], r126_cpo, self.store, trace_dir=self.trace_dir)
            self.assertEqual(v126_cpo.verdict, "FAIL")
            self.assertTrue(any("999.99" in f for f in v126_cpo.failures))

        # 3. Removing comparisons_json fails on all "of media per arm" requests
        media_per_arm_ids = [
            cid for cid, req in self.reqs.items() if "of media per arm" in req.question.lower()
        ]
        self.assertGreaterEqual(len(media_per_arm_ids), 14)
        for cid in media_per_arm_ids:
            row_empty = dict(self.rows[cid])
            row_empty["comparisons_json"] = "[]"
            v_emp, _, _ = evaluate_case_deterministic(self.reqs[cid], row_empty, self.store, trace_dir=self.trace_dir)
            self.assertEqual(v_emp.verdict, "FAIL", f"{cid} should FAIL when comparisons_json is empty")


if __name__ == "__main__":
    unittest.main()
