"""MatcherAgent: scores lost-vs-found candidate pairs using text, image, time, and location."""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from backend.ai.base import AIClient
from backend.config import (
    CATEGORY_MISMATCH_CAP,
    IMAGE_COMPARE_PRESCORE_THRESHOLD,
    LOCATION_ADJACENCY,
    LOCATION_PARTIAL_ADJACENT,
    LOCATION_PARTIAL_ZONE,
    LOCATION_ZONES,
    MATCH_THRESHOLD,
    MAX_TOP_MATCHES,
    MIN_CANDIDATE_MATCH_SCORE,
    SCORING_WEIGHTS,
    STATUS_MATCHED,
    STATUS_RECOVERED,
    STATUS_REJECTED,
    TIME_DECAY_HOURS,
    UPLOAD_DIR,
)
from backend.db import Item, Match, utc_now
from backend.schemas import ImageComparisonResult
from backend.security import generate_id, histogram_similarity, phash_similarity
from backend.services.activity_log import log_activity
from backend.services.status_machine import record_match_event

TOKEN_SYNONYMS: dict[str, str] = {
    "notebook": "laptop",
    "macbook": "laptop",
    "ultrabook": "laptop",
    "flask": "bottle",
    "hydroflask": "bottle",
    "thermos": "bottle",
    "tumbler": "bottle",
    "keychain": "keys",
    "key": "keys",
    "fob": "keys",
    "dark": "black",
    "navy": "blue",
    "gray": "grey",
    "scuffed": "scratched",
    "billfold": "wallet",
    "cardholder": "wallet",
}

TEXT_STOPWORDS: set[str] = {
    "the", "a", "an", "and", "or", "with", "on", "in", "at", "to", "of", "for",
    "is", "it", "my", "has", "have", "had", "near", "by", "from", "this", "that",
    "lost", "found", "item", "unknown", "other", "good",
}


def _norm_tokens(text: str) -> set[str]:
    raw = re.findall(r"[a-z0-9]+", text.lower())
    out: set[str] = set()
    for tok in raw:
        if tok in TEXT_STOPWORDS or len(tok) < 2:
            continue
        out.add(TOKEN_SYNONYMS.get(tok, tok))
    return out


def cosine_similarity(vec_a: list[float], vec_b: list[float]) -> float:
    """Compute cosine similarity clamped to [0.0, 1.0]."""
    if not vec_a or not vec_b or len(vec_a) != len(vec_b):
        return 0.0
    dot = sum(a * b for a, b in zip(vec_a, vec_b))
    na = math.sqrt(sum(a * a for a in vec_a))
    nb = math.sqrt(sum(b * b for b in vec_b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return max(0.0, min(1.0, dot / (na * nb)))


def compute_text_similarity(lost: Item, found: Item) -> float:
    """Use embedding cosine similarity if both embeddings exist, else weighted token overlap."""
    if lost.embedding_json and found.embedding_json:
        try:
            va = json.loads(lost.embedding_json)
            vb = json.loads(found.embedding_json)
            if isinstance(va, list) and isinstance(vb, list) and len(va) == len(vb):
                return cosine_similarity([float(x) for x in va], [float(x) for x in vb])
        except Exception:
            pass

    lost_text = f"{lost.category} {lost.color} {lost.brand} {lost.normalized_summary} {lost.description}"
    found_text = f"{found.category} {found.color} {found.brand} {found.normalized_summary} {found.description}"
    ta = _norm_tokens(lost_text)
    tb = _norm_tokens(found_text)
    if not ta or not tb:
        return 0.0

    intersection = len(ta & tb)
    union = len(ta | tb)
    jaccard = intersection / union if union else 0.0
    overlap_coeff = intersection / min(len(ta), len(tb))
    # Blend Jaccard with overlap coefficient so short concise descriptions match detailed ones fairly
    score = 0.45 * jaccard + 0.55 * overlap_coeff

    # Bonus for exact brand + color agreement
    if lost.brand != "unknown" and found.brand != "unknown" and lost.brand.lower() == found.brand.lower():
        score = min(1.0, score + 0.15)
    if lost.color != "unknown" and found.color != "unknown" and lost.color.lower() == found.color.lower():
        score = min(1.0, score + 0.10)
    return round(min(1.0, score), 4)


def compute_attribute_image_baseline(lost: Item, found: Item) -> float:
    """Baseline image/attribute overlap before optional ImageComparator invocation."""
    attr_score = 0.0
    if lost.category == found.category:
        attr_score += 0.35
    if lost.color != "unknown" and found.color != "unknown":
        attr_score += 0.35 if lost.color.lower() == found.color.lower() else 0.0
    elif lost.dominant_color and found.dominant_color and lost.dominant_color == found.dominant_color:
        attr_score += 0.25
    if lost.brand != "unknown" and found.brand != "unknown":
        attr_score += 0.30 if lost.brand.lower() == found.brand.lower() else 0.0

    pixel_score = None
    if lost.image_histogram and found.image_histogram:
        try:
            ha = json.loads(lost.image_histogram)
            hb = json.loads(found.image_histogram)
            h_sim = histogram_similarity(ha, hb)
            p_sim = phash_similarity(lost.image_phash, found.image_phash)
            pixel_score = 0.65 * h_sim + 0.35 * p_sim
        except Exception:
            pixel_score = None

    if pixel_score is not None:
        return round(min(1.0, 0.50 * pixel_score + 0.50 * attr_score), 4)
    return round(min(1.0, attr_score), 4)


def compute_time_score(lost_time: Any, found_time: Any) -> tuple[float, float | None]:
    """Found time must be >= lost time (otherwise 0). Returns (score, hours_diff)."""
    delta_hours = (found_time - lost_time).total_seconds() / 3600.0
    if delta_hours < 0:
        return 0.0, delta_hours
    score = math.exp(-delta_hours / TIME_DECAY_HOURS)
    return round(max(0.0, min(1.0, score)), 4), delta_hours


def compute_location_score(lost_loc: str, found_loc: str) -> tuple[float, str]:
    """Return (score, relation_label) using campus adjacency map and zones."""
    if lost_loc == found_loc:
        return 1.0, "same location"
    if found_loc in LOCATION_ADJACENCY.get(lost_loc, set()):
        return LOCATION_PARTIAL_ADJACENT, "adjacent location"
    if LOCATION_ZONES.get(lost_loc) == LOCATION_ZONES.get(found_loc):
        return LOCATION_PARTIAL_ZONE, "same campus zone"
    return 0.0, "different campus zone"


def _read_upload_bytes(filename: str | None) -> bytes | None:
    if not filename:
        return None
    path = Path(UPLOAD_DIR) / filename
    if path.is_file():
        try:
            return path.read_bytes()
        except OSError:
            return None
    return None


def _build_explanation(
    lost: Item,
    found: Item,
    score_total: float,
    score_time: float,
    hours_diff: float | None,
    loc_label: str,
    category_mismatch: bool,
) -> str:
    if category_mismatch:
        return f"Weak match (score {score_total:.1f}): category mismatch ({lost.category} vs {found.category}) capped score at {int(CATEGORY_MISMATCH_CAP)}."

    reasons: list[str] = []
    if lost.color != "unknown" and lost.color.lower() == found.color.lower():
        reasons.append(f"same color ({lost.color})")
    if lost.brand != "unknown" and lost.brand.lower() == found.brand.lower():
        reasons.append(f"same brand ({lost.brand})")
    if lost.category == found.category:
        reasons.append(f"matching category ({lost.category})")

    if hours_diff is not None and hours_diff < 0:
        reasons.append("found before reported loss time (time score = 0)")
    elif hours_diff is not None and score_time > 0:
        if hours_diff < 1:
            reasons.append(f"found {int(hours_diff * 60)}m after loss")
        else:
            reasons.append(f"found {round(hours_diff, 1)}h after loss")

    if loc_label:
        reasons.append(f"at {loc_label}")

    prefix = "Strong match" if score_total >= 75 else ("Potential match" if score_total >= MATCH_THRESHOLD else "Weak match")
    return f"{prefix}: {', '.join(reasons)}." if reasons else f"{prefix} (score {score_total:.1f})."


def score_pair(
    lost: Item,
    found: Item,
    ai_client: AIClient | None = None,
    run_image_comparator: bool = True,
) -> dict[str, Any]:
    """Compute full scoring breakdown between one lost item and one found item."""
    text_s = compute_text_similarity(lost, found)
    img_baseline = compute_attribute_image_baseline(lost, found)
    time_s, hours_diff = compute_time_score(lost.event_time, found.event_time)
    loc_s, loc_label = compute_location_score(lost.location, found.location)

    category_mismatch = lost.category != found.category

    pre_total = (
        SCORING_WEIGHTS["text"] * text_s
        + SCORING_WEIGHTS["image"] * img_baseline
        + SCORING_WEIGHTS["time"] * time_s
        + SCORING_WEIGHTS["location"] * loc_s
    ) * 100.0
    if category_mismatch:
        pre_total = min(pre_total, CATEGORY_MISMATCH_CAP)

    img_s = img_baseline
    img_compare_res: ImageComparisonResult | None = None
    img_compare_mode: str | None = None

    if run_image_comparator and ai_client is not None and pre_total >= IMAGE_COMPARE_PRESCORE_THRESHOLD:
        lost_bytes = _read_upload_bytes(lost.image_filename)
        found_bytes = _read_upload_bytes(found.image_filename)
        lost_meta = {"category": lost.category, "color": lost.color, "brand": lost.brand}
        found_meta = {"category": found.category, "color": found.color, "brand": found.brand}
        img_compare_res, img_compare_mode = ai_client.compare_images(
            lost_bytes, found_bytes, lost_meta, found_meta
        )
        img_s = round(img_compare_res.confidence, 4)

    total = (
        SCORING_WEIGHTS["text"] * text_s
        + SCORING_WEIGHTS["image"] * img_s
        + SCORING_WEIGHTS["time"] * time_s
        + SCORING_WEIGHTS["location"] * loc_s
    ) * 100.0

    if category_mismatch:
        total = min(total, CATEGORY_MISMATCH_CAP)
    total = round(min(100.0, max(0.0, total)), 2)

    explanation = _build_explanation(
        lost, found, total, time_s, hours_diff, loc_label, category_mismatch
    )

    return {
        "text": round(text_s, 4),
        "image": round(img_s, 4),
        "time": round(time_s, 4),
        "location": round(loc_s, 4),
        "total": total,
        "explanation": explanation,
        "image_compare": img_compare_res,
        "image_compare_mode": img_compare_mode,
        "pre_total": round(pre_total, 2),
    }


class MatcherAgent:
    """Matches a newly reported item against all active opposite-type items."""

    def __init__(self, ai_client: AIClient) -> None:
        self._ai = ai_client

    def run(self, db: Session, new_item: Item) -> list[Match]:
        """Find and persist top 3 matches for new_item; skips Recovered and Rejected pairs."""
        if new_item.status == STATUS_RECOVERED:
            return []

        opposite_type = "found" if new_item.item_type == "lost" else "lost"
        candidates = (
            db.query(Item)
            .filter(Item.item_type == opposite_type, Item.status != STATUS_RECOVERED)
            .all()
        )

        # Find already rejected pairs involving new_item
        existing_matches = (
            db.query(Match)
            .filter(
                (Match.lost_item_id == new_item.id)
                if new_item.item_type == "lost"
                else (Match.found_item_id == new_item.id)
            )
            .all()
        )
        rejected_partner_ids = {
            (m.found_item_id if new_item.item_type == "lost" else m.lost_item_id)
            for m in existing_matches
            if m.status == STATUS_REJECTED
        }
        existing_by_partner = {
            (m.found_item_id if new_item.item_type == "lost" else m.lost_item_id): m
            for m in existing_matches
        }

        scored_candidates: list[tuple[Item, dict[str, Any]]] = []
        for cand in candidates:
            if cand.id in rejected_partner_ids:
                continue
            lost_item = new_item if new_item.item_type == "lost" else cand
            found_item = cand if new_item.item_type == "lost" else new_item
            res = score_pair(lost_item, found_item, ai_client=self._ai, run_image_comparator=True)
            if res["total"] >= MIN_CANDIDATE_MATCH_SCORE:
                scored_candidates.append((cand, res))

        scored_candidates.sort(key=lambda pair: pair[1]["total"], reverse=True)
        top_candidates = scored_candidates[:MAX_TOP_MATCHES]

        created_or_updated: list[Match] = []
        for cand, res in top_candidates:
            lost_item = new_item if new_item.item_type == "lost" else cand
            found_item = cand if new_item.item_type == "lost" else new_item

            existing = existing_by_partner.get(cand.id)
            if existing is not None:
                continue

            match = Match(
                id=generate_id("mat"),
                lost_item_id=lost_item.id,
                found_item_id=found_item.id,
                score_text=res["text"],
                score_image=res["image"],
                score_time=res["time"],
                score_location=res["location"],
                score_total=res["total"],
                explanation=res["explanation"],
                image_compare_json=(
                    res["image_compare"].model_dump_json() if res["image_compare"] else None
                ),
                status=STATUS_MATCHED,
                created_at=utc_now(),
                updated_at=utc_now(),
            )
            db.add(match)
            db.flush()

            record_match_event(
                db,
                match.id,
                "reported",
                f"Lost report ({lost_item.category}) and Found report entered matching queue.",
                "System",
            )
            record_match_event(
                db,
                match.id,
                "matched",
                f"MatcherAgent scored candidate at {res['total']:.1f}%.",
                "MatcherAgent",
            )

            if res["total"] >= MATCH_THRESHOLD:
                if lost_item.status == "Reported":
                    lost_item.status = STATUS_MATCHED
                if found_item.status == "Reported":
                    found_item.status = STATUS_MATCHED

            if res["image_compare"] is not None:
                log_activity(
                    db,
                    agent_name="MatcherAgent",
                    action="ImageComparator evaluated pair",
                    reasoning=(
                        f"Pre-score {res['pre_total']:.1f} >= {IMAGE_COMPARE_PRESCORE_THRESHOLD}; "
                        f"same_object='{res['image_compare'].same_object}' "
                        f"({int(res['image_compare'].confidence * 100)}%)."
                    ),
                    item_id=new_item.id,
                    match_id=match.id,
                    ai_mode=res["image_compare_mode"] or "mock",
                )

            log_activity(
                db,
                agent_name="MatcherAgent",
                action="Created match candidate",
                reasoning=(
                    f"Scored {res['total']:.1f}/100 "
                    f"(text={res['text']:.2f}, img={res['image']:.2f}, time={res['time']:.2f}, loc={res['location']:.2f})."
                ),
                item_id=new_item.id,
                match_id=match.id,
                ai_mode="mock",
            )
            created_or_updated.append(match)

        db.flush()
        return created_or_updated
