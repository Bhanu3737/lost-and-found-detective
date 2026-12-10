"""VisionVerifierAgent ('Detective'): side-by-side photo check & photo-based ownership questions."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

import backend.config as cfg
from backend.ai.base import AIClient
from backend.config import MAX_VERIFICATION_QUESTIONS, VERIFIED_OR_LATER_STATUSES
from backend.db import Item, Match, utc_now
from backend.schemas import DetectiveReportPublic, serialize_detective_report
from backend.services.activity_log import log_activity
from backend.services.status_machine import record_match_event

_VERDICT_MAP: dict[str, str] = {
    "yes": "same",
    "likely": "likely_same",
    "no": "different",
}


def _safe_json_list(raw: str | None) -> list[str]:
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
        return [str(x) for x in parsed] if isinstance(parsed, list) else []
    except Exception:
        return []


def _load_item_photo(filename: str | None) -> bytes | None:
    if not filename:
        return None
    path = Path(cfg.UPLOAD_DIR) / filename
    if path.is_file():
        try:
            return path.read_bytes()
        except OSError:
            return None
    return None


def _item_meta(item: Item) -> dict[str, Any]:
    return {
        "id": item.id,
        "category": item.category,
        "color": item.color,
        "brand": item.brand,
        "condition": item.condition,
        "description": item.description,
        "distinguishing_features": _safe_json_list(item.distinguishing_features),
        "private_details": _safe_json_list(item.private_details),
    }


class VisionVerifierAgent:
    """Detective agent comparing photos and generating tricky photo-based ownership questions."""

    def __init__(self, ai_client: AIClient) -> None:
        self._ai = ai_client

    def run(self, db: Session, match: Match) -> DetectiveReportPublic:
        """
        Inspect lost & found photos, generate a Detective Report, merge photo-based
        ownership questions into match.questions_json (max 5, no duplicates),
        and log activity + match timeline events.
        """
        lost_item = match.lost_item
        found_item = match.found_item

        lost_bytes = _load_item_photo(lost_item.image_filename)
        found_bytes = _load_item_photo(found_item.image_filename)
        lost_meta = _item_meta(lost_item)
        found_meta = _item_meta(found_item)

        cmp_res, cmp_mode = self._ai.compare_images(lost_bytes, found_bytes, lost_meta, found_meta)
        verdict = _VERDICT_MAP.get(cmp_res.same_object, "likely_same")
        confidence = round(min(100.0, max(0.0, cmp_res.confidence * 100.0)), 1)

        detective_questions, q_mode = self._ai.generate_detective_questions(
            found_bytes, found_meta, lost_meta
        )

        effective_mode = "fallback" if "fallback" in (cmp_mode, q_mode) else (
            "gemini" if "gemini" in (cmp_mode, q_mode) else "mock"
        )

        # Merge detective questions into match.questions_json without duplicating (max 5)
        try:
            existing = json.loads(match.questions_json) if match.questions_json else []
            if not isinstance(existing, list):
                existing = []
        except Exception:
            existing = []

        merged: list[dict[str, Any]] = [dict(q) for q in existing if isinstance(q, dict)]
        seen_ids = {str(q.get("id", "")).strip().lower() for q in merged}
        seen_prompts = {str(q.get("prompt", "")).strip().lower() for q in merged}
        has_trap = any(bool(q.get("is_trap", False)) for q in merged)

        non_traps = [q for q in detective_questions if not q.is_trap]
        traps = [q for q in detective_questions if q.is_trap]

        added_count = 0
        for q in non_traps + ([] if has_trap else traps):
            if len(merged) >= MAX_VERIFICATION_QUESTIONS:
                break
            q_dict = q.model_dump()
            q_dict["source"] = "detective"
            qid = str(q_dict["id"]).strip().lower()
            qprompt = str(q_dict["prompt"]).strip().lower()
            if qid in seen_ids or qprompt in seen_prompts:
                continue
            merged.append(q_dict)
            seen_ids.add(qid)
            seen_prompts.add(qprompt)
            added_count += 1

        match.questions_json = json.dumps(merged[:MAX_VERIFICATION_QUESTIONS])

        # Store detective report in match.image_compare_json under "detective" key
        try:
            cmp_payload = json.loads(match.image_compare_json) if match.image_compare_json else {}
            if not isinstance(cmp_payload, dict):
                cmp_payload = {}
        except Exception:
            cmp_payload = {}

        raw_detective = {
            "verdict": verdict,
            "confidence": confidence,
            "matching_features": list(cmp_res.matching_features),
            "differing_features": list(cmp_res.differing_features),
            "reasoning": cmp_res.reasoning,
            "mode": effective_mode,
        }
        cmp_payload["detective"] = raw_detective
        match.image_compare_json = json.dumps(cmp_payload)
        match.updated_at = utc_now()

        photo_note = (
            "both photos"
            if (lost_bytes and found_bytes)
            else ("text/attribute fallback (photo missing)")
        )
        log_activity(
            db,
            agent_name="VisionVerifierAgent",
            action="Ran AI Vision Detective check",
            reasoning=(
                f"Evaluated match using {photo_note}: verdict='{verdict}' ({confidence:.1f}% confidence); "
                f"merged {added_count} detective question(s)."
            ),
            item_id=match.lost_item_id,
            match_id=match.id,
            ai_mode=effective_mode,
        )
        record_match_event(
            db,
            match.id,
            "vision_check",
            f"VisionVerifierAgent reported verdict '{verdict}' ({confidence:.1f}% confidence).",
            "VisionVerifierAgent",
        )
        db.flush()

        is_unlocked = match.status in VERIFIED_OR_LATER_STATUSES
        return serialize_detective_report(raw_detective, is_unlocked)
