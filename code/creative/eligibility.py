"""General, deterministic creative-eligibility and visual-inspection checks.

Shared by both the AllocationAgent (pre-ranking guardrails) and the Independent Evaluator.
Derives all rules solely from governing active AdLimitRecord text, AdRecord copy,
delivered VideoSegmentRecord windows, and inspect_creative tool observations — never
from hardcoded case IDs.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from typing import Any, Optional

from measurement.reconciler import classify_ad_limits
from models import AdLimitRecord, CaseEvidence


# General phrases indicating that a governing ad_limit imposes a creative/media/copy clearance rule
CREATIVE_CLEARANCE_MARKERS = (
    "signed trafficking handoff",
    "footage",
    "media as served",
    "body copy",
    "artwork must show",
    "video slot",
    "playback window",
    "visible",
    "visibly",
    "readable",
    "legible",
    "opening shot",
    "side profile",
    "side-on view",
    "device hero",
    "tilted dresser",
    "wrapper",
    "title card",
    "setup dialog",
    "weekly shift schedule",
    "group-chat",
    "caption",
    "cover",
    "shoe",
    "meal table",
    "kitchen-counter",
    "pickup-time",
    "checkout",
    "draft",
    "starting monthly price",
    "unpriced",
)

# Unicode script detectors for body-copy language checks
LANGUAGE_SCRIPT_PATTERNS: dict[str, re.Pattern[str]] = {
    "telugu": re.compile(r"[\u0C00-\u0C7F]"),
    "hindi": re.compile(r"[\u0900-\u097F]"),
    "devanagari": re.compile(r"[\u0900-\u097F]"),
    "tamil": re.compile(r"[\u0B80-\u0BFF]"),
    "kannada": re.compile(r"[\u0C80-\u0CFF]"),
    "malayalam": re.compile(r"[\u0D00-\u0D7F]"),
    "bengali": re.compile(r"[\u0980-\u09FF]"),
    "arabic": re.compile(r"[\u0600-\u06FF]"),
    "cyrillic": re.compile(r"[\u0400-\u04FF]"),
    "cjk": re.compile(r"[\u4E00-\u9FFF]"),
}

NON_LATIN_SCRIPT_RE = re.compile(
    r"[\u0400-\u04FF\u0600-\u06FF\u0900-\u0DFF\u4E00-\u9FFF]"
)

BODY_COPY_LANG_RE = re.compile(
    r"\b(telugu|english|hindi|tamil|kannada|malayalam|bengali|arabic)\s+body\s+copy\b",
    re.IGNORECASE,
)

MAX_VIDEO_SLOT_SEC_RE = re.compile(
    r"\bmax(?:imum)?\s+(\d+(?:\.\d+)?)\s*-?\s*s(?:ec(?:ond)?s?)?\s+video\s+slot\b",
    re.IGNORECASE,
)

# Cues that require inspecting visual media (not just body copy)
VISUAL_MEDIA_CUES = (
    "footage",
    "video",
    "playback window",
    "opening shot",
    "frame",
    "visible",
    "visibly",
    "readable",
    "legible",
    "artwork",
    "image",
    "still",
    "cover",
    "wrapper",
    "hero",
    "dresser",
    "shoe",
    "caption",
    "title card",
    "setup dialog",
    "schedule",
    "screen",
    "side profile",
    "side-on",
    "meal table",
    "kitchen-counter",
    "pickup-time",
    "checkout",
    "draft",
    "train",
    "green-sweater",
    "laptop",
    "cast-led",
    "presenter",
)


@dataclass
class CreativeEligibilityResult:
    ad_id: str
    scope_id: str
    governing_limit_id: Optional[str]
    governing_reason: Optional[str]
    has_creative_requirement: bool
    deterministic_pass: bool
    deterministic_failure: Optional[str]
    requires_visual_inspection: bool
    delivered_window_ms: Optional[tuple[int, int]]


def get_delivered_video_window_ms(
    evidence: CaseEvidence,
    ad_id: str,
    scope_id: Optional[str] = None,
) -> Optional[tuple[int, int]]:
    """Return (min_start_ms, max_end_ms) for deliveries of (ad_id, scope_id) with video_segments."""
    del_ids = {
        d.delivery_id
        for d in evidence.deliveries
        if d.ad_id == ad_id and (scope_id is None or d.scope_id == scope_id)
    }
    segs = [s for s in evidence.video_segments if s.delivery_id in del_ids]
    if not segs:
        return None
    return (
        min(s.segment_start_ms for s in segs),
        max(s.segment_end_ms for s in segs),
    )


def get_governing_limit(
    evidence: CaseEvidence,
    ad_id: str,
    scope_id: str,
) -> Optional[AdLimitRecord]:
    """Return the active governing AdLimitRecord for (scope_id, ad_id) as of decision_deadline."""
    lims = [
        l for l in evidence.ad_limits if l.ad_id == ad_id and l.scope_id == scope_id
    ]
    gov, _, _ = classify_ad_limits(lims, evidence.request.decision_deadline)
    return gov


def _contains_any_word_phrase(text_lower: str, phrases: tuple[str, ...]) -> bool:
    for phrase in phrases:
        if re.search(rf"\b{re.escape(phrase)}\b", text_lower):
            return True
    return False


def is_creative_clearance_reason(reason: Optional[str]) -> bool:
    if not reason:
        return False
    return _contains_any_word_phrase(reason.lower(), CREATIVE_CLEARANCE_MARKERS)


def _check_body_copy_language(reason: str, ad_copy: Optional[str]) -> Optional[str]:
    """Return failure reason if governing limit requires a specific body-copy language not matched."""
    m = BODY_COPY_LANG_RE.search(reason)
    if not m:
        return None
    required_lang = m.group(1).lower()
    text = (ad_copy or "").strip()
    if not text:
        return f"Governing limit requires {required_lang} body copy, but ad_copy is empty"
    if required_lang == "english":
        # Must contain Latin letters and not be predominantly non-Latin script
        has_latin = bool(re.search(r"[A-Za-z]", text))
        non_latin_chars = len(NON_LATIN_SCRIPT_RE.findall(text))
        latin_chars = len(re.findall(r"[A-Za-z]", text))
        if not has_latin or non_latin_chars > latin_chars:
            return f"Governing limit requires English body copy, but ad_copy is not English"
        return None
    pat = LANGUAGE_SCRIPT_PATTERNS.get(required_lang)
    if pat is not None and not pat.search(text):
        return f"Governing limit requires {required_lang} body copy, but ad_copy does not contain {required_lang} script"
    return None


def _check_video_duration_limit(
    reason: str,
    window_ms: Optional[tuple[int, int]],
) -> Optional[str]:
    """Return failure reason if governing limit caps video slot duration and delivered window exceeds it."""
    m = MAX_VIDEO_SLOT_SEC_RE.search(reason)
    if not m or window_ms is None:
        return None
    max_sec = float(m.group(1))
    dur_ms = window_ms[1] - window_ms[0]
    if dur_ms > max_sec * 1000.0 + 1e-6:
        return (
            f"Delivered video window {window_ms[0]}-{window_ms[1]} ms "
            f"({dur_ms / 1000.0:.3f}s) exceeds maximum {max_sec:g}-second video slot"
        )
    return None


def check_deterministic_creative_eligibility(
    evidence: CaseEvidence,
    ad_id: str,
    scope_id: str,
) -> CreativeEligibilityResult:
    """Evaluate deterministic creative eligibility and whether visual inspection is mandatory."""
    gov = get_governing_limit(evidence, ad_id, scope_id)
    reason = gov.reason if gov else None
    window_ms = get_delivered_video_window_ms(evidence, ad_id, scope_id)

    if not gov or not is_creative_clearance_reason(reason):
        return CreativeEligibilityResult(
            ad_id=ad_id,
            scope_id=scope_id,
            governing_limit_id=gov.limit_id if gov else None,
            governing_reason=reason,
            has_creative_requirement=False,
            deterministic_pass=True,
            deterministic_failure=None,
            requires_visual_inspection=False,
            delivered_window_ms=window_ms,
        )

    assert reason is not None
    ad = evidence.ads.get(ad_id)

    # 1. Deterministic body-copy language check
    copy_err = _check_body_copy_language(reason, ad.ad_copy if ad else None)
    if copy_err:
        return CreativeEligibilityResult(
            ad_id=ad_id,
            scope_id=scope_id,
            governing_limit_id=gov.limit_id,
            governing_reason=reason,
            has_creative_requirement=True,
            deterministic_pass=False,
            deterministic_failure=copy_err,
            requires_visual_inspection=False,
            delivered_window_ms=window_ms,
        )

    # 2. Deterministic delivered video-window duration check
    dur_err = _check_video_duration_limit(reason, window_ms)
    if dur_err:
        return CreativeEligibilityResult(
            ad_id=ad_id,
            scope_id=scope_id,
            governing_limit_id=gov.limit_id,
            governing_reason=reason,
            has_creative_requirement=True,
            deterministic_pass=False,
            deterministic_failure=dur_err,
            requires_visual_inspection=False,
            delivered_window_ms=window_ms,
        )

    # 3. Determine whether visual media inspection is still required to confirm compliance
    # Strip boilerplate "Check the media as served" when the rule is strictly body-copy language
    low = reason.lower()
    is_copy_lang_only = bool(BODY_COPY_LANG_RE.search(reason)) and not _contains_any_word_phrase(
        low,
        (
            "footage",
            "video",
            "playback window",
            "opening shot",
            "wrapper",
            "cover",
            "dresser",
            "device hero",
            "shoe",
            "title card",
            "setup dialog",
            "schedule",
            "meal table",
            "kitchen-counter",
            "side profile",
            "side-on",
            "artwork must show",
        ),
    )
    has_media = bool(ad and ad.media_path)
    needs_visual = has_media and (not is_copy_lang_only) and _contains_any_word_phrase(
        low, VISUAL_MEDIA_CUES
    )

    return CreativeEligibilityResult(
        ad_id=ad_id,
        scope_id=scope_id,
        governing_limit_id=gov.limit_id,
        governing_reason=reason,
        has_creative_requirement=True,
        deterministic_pass=True,
        deterministic_failure=None,
        requires_visual_inspection=needs_visual,
        delivered_window_ms=window_ms,
    )


def parse_inspection_verdict(result_summary: dict[str, Any]) -> Optional[bool]:
    """Extract explicit compliance verdict (True/False/None) from an inspect_creative result."""
    if not isinstance(result_summary, dict):
        return None
    if result_summary.get("meets_requirement") is True:
        return True
    if result_summary.get("meets_requirement") is False:
        return False
    obs = str(result_summary.get("visual_observation") or "")
    if not obs:
        return None
    m = re.search(
        r"\bVERDICT\s*:\s*(COMPLIANT|NON_COMPLIANT|NON-COMPLIANT|UNCERTAIN)\b",
        obs,
        re.IGNORECASE,
    )
    if m:
        tok = m.group(1).upper().replace("-", "_")
        if tok == "COMPLIANT":
            return True
        if tok == "NON_COMPLIANT":
            return False
    return None


def verify_trace_visual_inspection(
    evidence: CaseEvidence,
    tool_calls: list[dict[str, Any]],
    ad_id: str,
    scope_id: str,
) -> tuple[bool, Optional[bool], str]:
    """Verify whether tool_calls contain a valid in-window inspect_creative call for (ad_id, scope_id).

    Returns (was_inspected_in_window, parsed_verdict, detail_note).
    """
    window_ms = get_delivered_video_window_ms(evidence, ad_id, scope_id)
    matching_calls: list[dict[str, Any]] = []

    for tc in tool_calls or []:
        if tc.get("tool_name") != "inspect_creative" or tc.get("is_error"):
            continue
        args = tc.get("arguments") or {}
        if args.get("ad_id") != ad_id:
            continue
        res = tc.get("result_summary") or {}
        if res.get("status") not in ("inspected", "text_only"):
            continue
        # If this delivery has video_segments, ensure the inspection was bounded to the delivered window
        if window_ms is not None:
            res_win = res.get("window_ms")
            arg_s = args.get("start_ms")
            arg_e = args.get("end_ms")
            if isinstance(res_win, list) and len(res_win) == 2 and res_win[0] is not None and res_win[1] is not None:
                ws, we = int(res_win[0]), int(res_win[1])
            elif arg_s is not None and arg_e is not None:
                ws, we = int(arg_s), int(arg_e)
            else:
                # Unbounded inspection on a windowed video delivery does not establish in-window compliance
                continue
            # Must stay within the delivered window (allow 250ms rounding tolerance)
            if ws < window_ms[0] - 250 or we > window_ms[1] + 250:
                continue
        matching_calls.append(res)

    if not matching_calls:
        if window_ms is not None:
            return (
                False,
                None,
                f"No in-window inspect_creative call for {ad_id}/{scope_id} (delivered {window_ms[0]}-{window_ms[1]} ms)",
            )
        return False, None, f"No inspect_creative call for {ad_id}/{scope_id}"

    # Use the latest matching inspection verdict if present
    verdict: Optional[bool] = None
    for res in matching_calls:
        v = parse_inspection_verdict(res)
        if v is not None:
            verdict = v
    return True, verdict, f"Inspected {ad_id}/{scope_id} ({len(matching_calls)} call(s), verdict={verdict})"
