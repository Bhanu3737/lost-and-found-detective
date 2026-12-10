"""Dashboard statistics and campus hotspot analytics."""

from __future__ import annotations

from collections import Counter, defaultdict
from sqlalchemy.orm import Session

from backend.ai.base import AIClient
from backend.config import CAMPUS_LOCATIONS, LOCATION_ZONES, STATUS_RECOVERED
from backend.db import Item, Match
from backend.schemas import (
    CategoryCount,
    HotspotsResponse,
    HourCount,
    LocationHotspot,
    StatsResponse,
)


def compute_stats(db: Session) -> StatsResponse:
    """Compute overall dashboard metrics."""
    total_lost = db.query(Item).filter(Item.item_type == "lost").count()
    total_found = db.query(Item).filter(Item.item_type == "found").count()
    matches = db.query(Match).all()
    total_matches = len(matches)
    recovered_count = db.query(Match).filter(Match.status == STATUS_RECOVERED).count()
    # Also count directly seeded historical recovered items if not paired in matches
    recovered_lost_items = db.query(Item).filter(Item.item_type == "lost", Item.status == STATUS_RECOVERED).count()
    effective_recovered = max(recovered_count, recovered_lost_items)

    avg_conf = (
        round(sum(m.score_total for m in matches) / total_matches, 1)
        if total_matches > 0
        else 0.0
    )
    recovery_rate = (
        round((effective_recovered / total_lost) * 100.0, 1)
        if total_lost > 0
        else 0.0
    )

    return StatsResponse(
        total_lost=total_lost,
        total_found=total_found,
        total_matches=total_matches,
        recovered_count=effective_recovered,
        avg_match_confidence=avg_conf,
        recovery_rate=recovery_rate,
    )


def compute_hotspots(db: Session, ai_client: AIClient) -> HotspotsResponse:
    """Aggregate per-location lost/found/recovery stats, top categories, peak hours, and AI insight."""
    items = db.query(Item).all()

    loc_lost: Counter[str] = Counter()
    loc_found: Counter[str] = Counter()
    loc_recovered: Counter[str] = Counter()
    loc_hours: dict[str, Counter[int]] = defaultdict(Counter)
    cat_lost: Counter[str] = Counter()
    global_hours: Counter[int] = Counter()

    for item in items:
        if item.item_type == "lost":
            loc_lost[item.location] += 1
            cat_lost[item.category] += 1
            if item.event_time:
                h = item.event_time.hour
                loc_hours[item.location][h] += 1
                global_hours[h] += 1
            if item.status == STATUS_RECOVERED:
                loc_recovered[item.location] += 1
        elif item.item_type == "found":
            loc_found[item.location] += 1

    location_rows: list[LocationHotspot] = []
    for loc in CAMPUS_LOCATIONS:
        lost_c = loc_lost[loc]
        found_c = loc_found[loc]
        rec_c = loc_recovered[loc]
        rate = round((rec_c / lost_c) * 100.0, 1) if lost_c > 0 else 0.0
        peak_h = loc_hours[loc].most_common(1)[0][0] if loc_hours[loc] else None
        location_rows.append(
            LocationHotspot(
                location=loc,
                zone=LOCATION_ZONES.get(loc, "Campus"),
                lost_count=lost_c,
                found_count=found_c,
                recovered_count=rec_c,
                recovery_rate=rate,
                peak_hour=peak_h,
            )
        )

    top_categories = [
        CategoryCount(category=cat, count=cnt)
        for cat, cnt in cat_lost.most_common(3)
    ]

    hourly_distribution = [
        HourCount(hour=h, count=global_hours[h])
        for h in range(24)
    ]

    top_loc = loc_lost.most_common(1)[0][0] if loc_lost else "Library"
    top_cat = cat_lost.most_common(1)[0][0] if cat_lost else "Electronics"
    peak_hour = global_hours.most_common(1)[0][0] if global_hours else 16

    insight_text, ai_mode = ai_client.generate_hotspot_insight(
        {
            "top_location": top_loc,
            "top_category": top_cat,
            "peak_hour": peak_hour,
            "total_lost": sum(loc_lost.values()),
        }
    )

    return HotspotsResponse(
        locations=location_rows,
        top_categories=top_categories,
        hourly_distribution=hourly_distribution,
        ai_insight=insight_text,
        ai_mode=ai_mode,
    )
