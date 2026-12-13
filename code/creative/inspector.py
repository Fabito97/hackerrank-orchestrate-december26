"""Multimodal creative asset inspector (images and videos) with persistent disk cache."""

from __future__ import annotations

import base64
import hashlib
import json
import threading
import time
from pathlib import Path
from typing import Any, Optional

from models import AdRecord, LLMUsageRecord, VideoSegmentRecord

MIME_BY_EXT = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".mp4": "video/mp4",
}

MEDIA_TYPE_BY_EXT = {
    ".jpg": "image",
    ".jpeg": "image",
    ".png": "image",
    ".webp": "image",
    ".mp4": "video",
}


class CreativeInspector:
    """Inspects ad images/videos inline with Gemini and caches observations by asset + query."""

    def __init__(
        self,
        dataset_dir: Path | str,
        cache_path: Optional[Path | str] = "code/traces/media_cache.json",
    ) -> None:
        self.dataset_dir = Path(dataset_dir).resolve()
        self.cache_path = Path(cache_path) if cache_path else None
        self._lock = threading.Lock()
        self._cache: dict[str, dict[str, Any]] = {}
        self._load_cache()

    def _load_cache(self) -> None:
        if self.cache_path and self.cache_path.exists():
            try:
                data = json.loads(self.cache_path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    self._cache = data
            except Exception:  # noqa: BLE001
                self._cache = {}

    def _save_cache(self) -> None:
        if not self.cache_path:
            return
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        self.cache_path.write_text(
            json.dumps(self._cache, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )

    def _cache_key(
        self,
        media_path: str,
        question_focus: str,
        start_ms: Optional[int],
        end_ms: Optional[int],
    ) -> str:
        norm = f"v4|{media_path.strip().lower()}|{question_focus.strip().lower()}|{start_ms}|{end_ms}"
        return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:24]

    def inspect_asset(
        self,
        *,
        case_id: str,
        ad: Optional[AdRecord],
        question_focus: str,
        client: Any,
        model: str,
        usage_tracker: Any,
        estimate_cost_fn: Any,
        start_ms: Optional[int] = None,
        end_ms: Optional[int] = None,
        video_segments: Optional[list[VideoSegmentRecord]] = None,
        timeout_seconds: float = 90.0,
    ) -> dict[str, Any]:
        """Inspect copy/CTA and actual image/video file for an ad."""
        if ad is None:
            return {"status": "not_found", "error": "Ad record not found in dataset."}

        base_info: dict[str, Any] = {
            "ad_id": ad.ad_id,
            "brand": ad.brand,
            "ad_source": ad.ad_source,
            "ad_copy": ad.ad_copy,
            "cta": ad.cta,
            "media_path": ad.media_path,
        }
        if video_segments:
            base_info["video_segments"] = [
                {
                    "segment_report_id": s.segment_report_id,
                    "start_ms": s.segment_start_ms,
                    "end_ms": s.segment_end_ms,
                    "playbacks_at_start": s.playbacks_at_start,
                    "playbacks_at_end": s.playbacks_at_end,
                    "cta_clicks": s.cta_clicks,
                }
                for s in video_segments
            ]

        if not ad.media_path:
            base_info["status"] = "text_only"
            base_info["visual_observation"] = "No image or video file attached (text-only ad)."
            return base_info

        # Resolve strictly inside dataset_dir
        rel = ad.media_path.lstrip("/\\")
        asset_path = (self.dataset_dir / rel).resolve()
        if not str(asset_path).startswith(str(self.dataset_dir)) or not asset_path.exists():
            base_info["status"] = "decode_error"
            base_info["error"] = f"Media file missing or outside dataset: {ad.media_path}"
            return base_info

        ext = asset_path.suffix.lower()
        mime_type = MIME_BY_EXT.get(ext)
        media_type = MEDIA_TYPE_BY_EXT.get(ext)
        if not mime_type or not media_type:
            base_info["status"] = "decode_error"
            base_info["error"] = f"Unsupported media format: {ext}"
            return base_info

        ckey = self._cache_key(ad.media_path, question_focus, start_ms, end_ms)
        with self._lock:
            if ckey in self._cache:
                cached = dict(base_info)
                cached.update(self._cache[ckey])
                cached["from_cache"] = True
                return cached

        # Encode media inline
        try:
            raw_bytes = asset_path.read_bytes()
            b64_data = base64.b64encode(raw_bytes).decode("ascii")
        except Exception as exc:  # noqa: BLE001
            base_info["status"] = "decode_error"
            base_info["error"] = f"Failed reading media bytes: {exc}"
            return base_info

        window_note = ""
        if start_ms is not None or end_ms is not None:
            s_sec = (start_ms / 1000.0) if start_ms is not None else 0.0
            e_sec = (end_ms / 1000.0) if end_ms is not None else None
            if e_sec is not None:
                window_note = (
                    f"\nIMPORTANT TIME WINDOW: Focus specifically on what is visible/audible "
                    f"between {s_sec:.3f}s ({start_ms} ms) and {e_sec:.3f}s ({end_ms} ms) of the video. "
                    f"Explicitly distinguish whether the requested detail appears INSIDE [{s_sec:.3f}s, {e_sec:.3f}s] "
                    f"versus only outside that window."
                )
            else:
                window_note = f"\nIMPORTANT TIME WINDOW: Focus from {s_sec:.3f}s ({start_ms} ms) onward."

        prompt = (
            f"Inspect this advertising creative ({media_type}) for ad {ad.ad_id} ({ad.brand or 'client'}).\n"
            f"Ad copy: {ad.ad_copy or 'N/A'}\n"
            f"CTA: {ad.cta or 'N/A'}\n"
            f"Inspection question: {question_focus}"
            f"{window_note}\n\n"
            "Return a concise, factual visual report:\n"
            "1. Exact observable scenes, objects, and any on-screen text (verbatim) ONLY inside the specified time window.\n"
            "2. For videos, include exact timestamps (MM:SS–MM:SS) for key shots/text. NEVER attribute captions or scenes from earlier/later in the video to the specified window.\n"
            "3. Package rule: The delivered ad package includes BOTH the media file AND the supplied Ad copy / CTA above. Evaluate visual/headline requirements from the media AND body-copy/caption requirements from the supplied Ad copy + media together (do NOT reject an asset just because a required caption is in Ad copy rather than overlaid on the image).\n"
            "4. Direct factual answer to the inspection question (do NOT guess or assume anything not clearly visible).\n"
            "5. Final line MUST be exactly one of: VERDICT: COMPLIANT, VERDICT: NON_COMPLIANT, or VERDICT: UNCERTAIN.\n"
            "   - Output VERDICT: NON_COMPLIANT if the required visual cue/text is absent from both media and supplied copy (as applicable), blurry/unreadable, only appears outside the specified window, OR if the asset/window matches a pattern explicitly rejected by the governing requirement (e.g. side profile, lifestyle shot, solo counter, checkout capture, headline-only).\n"
            "   - Output VERDICT: COMPLIANT ONLY if every positive requirement is unambiguously satisfied by the delivered package (media + supplied Ad copy/CTA) inside the specified window and no exclusion applies."
        )

        input_blocks = [
            {"type": media_type, "mime_type": mime_type, "data": b64_data},
            {"type": "text", "text": prompt},
        ]

        last_err: Optional[Exception] = None
        retries = 0
        for attempt in range(3):
            try:
                interaction = client.interactions.create(
                    model=model,
                    input=input_blocks,
                    generation_config={"thinking_level": "medium"},
                    timeout=timeout_seconds,
                )
                usage = getattr(interaction, "usage", None)
                in_tok = int(getattr(usage, "total_input_tokens", 0) or 0)
                out_tok = int(getattr(usage, "total_output_tokens", 0) or 0)
                th_tok = int(getattr(usage, "total_thought_tokens", 0) or 0)
                ca_tok = int(getattr(usage, "total_cached_tokens", 0) or 0)
                tot_tok = int(getattr(usage, "total_tokens", 0) or (in_tok + out_tok))
                usage_tracker.record(
                    LLMUsageRecord(
                        case_id=case_id,
                        stage="inspect_creative",
                        provider="google",
                        model=model,
                        input_tokens=in_tok,
                        output_tokens=out_tok,
                        thought_tokens=th_tok,
                        cached_tokens=ca_tok,
                        total_tokens=tot_tok,
                        retries=retries,
                        estimated_cost_usd=estimate_cost_fn(model, in_tok, out_tok),
                    )
                )
                obs_text = (getattr(interaction, "output_text", "") or "").strip()
                from .eligibility import parse_inspection_verdict

                obs_payload: dict[str, Any] = {
                    "status": "inspected",
                    "question_focus": question_focus,
                    "window_ms": [start_ms, end_ms] if (start_ms is not None or end_ms is not None) else None,
                    "visual_observation": obs_text,
                }
                verdict = parse_inspection_verdict(obs_payload)
                if verdict is not None:
                    obs_payload["meets_requirement"] = verdict
                with self._lock:
                    self._cache[ckey] = obs_payload
                    self._save_cache()
                result = dict(base_info)
                result.update(obs_payload)
                result["from_cache"] = False
                return result
            except Exception as exc:  # noqa: BLE001
                last_err = exc
                err_str = str(exc).lower()
                if "per day" in err_str:
                    break
                retries += 1
                if attempt < 2:
                    time.sleep(2 ** attempt)

        base_info["status"] = "decode_error"
        base_info["error"] = f"Multimodal inspection failed: {last_err}"
        return base_info
