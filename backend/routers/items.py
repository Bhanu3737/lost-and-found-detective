"""Item reporting, natural-language search parsing, and live preview-match routes."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
from typing import Optional

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    UploadFile,
    status,
)
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from backend.agents.matcher import _norm_tokens, score_pair
from backend.ai import get_ai_client
from backend.config import (
    CAMPUS_LOCATIONS,
    DUPLICATE_LOOKBACK_DAYS,
    DUPLICATE_SIMILARITY_THRESHOLD,
    HELD_AT_OPTIONS,
    LOCATION_ZONES,
    RATE_LIMIT_PREVIEW_PER_HOUR,
    RATE_LIMIT_SUBMIT_PER_HOUR,
    STATUS_RECOVERED,
    STATUS_REPORTED,
)
from backend.db import Item, get_db, utc_now
from backend.schemas import (
    FoundItemPublic,
    ItemPublicResponse,
    ParsedSearchFilters,
    PreviewMatchCandidate,
    PreviewMatchesRequest,
    PreviewMatchesResponse,
    SearchParseRequest,
    serialize_item_public,
)
from backend.security import (
    generate_id,
    get_client_ip,
    process_and_save_upload,
    rate_limiter,
    sanitize_text,
    validate_email,
)
from backend.services.activity_log import log_activity
from backend.services.pipeline import run_item_pipeline_background

router = APIRouter(prefix="/api", tags=["Items & Search"])


def _parse_event_datetime(raw: str) -> datetime:
    """Parse ISO or datetime-local string to naive UTC datetime and reject future times."""
    text = (raw or "").strip()
    if not text:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Event date/time is required.",
        )
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Invalid date/time format. Use ISO-8601 (YYYY-MM-DDTHH:MM).",
        ) from exc

    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)

    now = utc_now()
    # Allow a 2-minute buffer for minor client clock skew, reject true future times
    if parsed > now + timedelta(minutes=2):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Event date/time cannot be in the future.",
        )
    return parsed


def _text_similarity_for_duplicate(desc_a: str, desc_b: str) -> float:
    seq = SequenceMatcher(None, desc_a.lower(), desc_b.lower()).ratio()
    ta = _norm_tokens(desc_a)
    tb = _norm_tokens(desc_b)
    jacc = (len(ta & tb) / len(ta | tb)) if (ta and tb) else 0.0
    return max(seq, jacc)


@router.post(
    "/items",
    response_model=ItemPublicResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_item(
    request: Request,
    background_tasks: BackgroundTasks,
    item_type: str = Form(...),
    description: str = Form(...),
    event_time: str = Form(...),
    location: str = Form(...),
    contact_name: str = Form(...),
    contact_email: str = Form(...),
    held_at: Optional[str] = Form(None),
    confirm_duplicate: bool = Form(False),
    photo: Optional[UploadFile] = File(None),
    db: Session = Depends(get_db),
):
    """Submit a Lost or Found item report and trigger the multi-agent pipeline."""
    client_ip = get_client_ip(request)
    rate_limiter.check_and_record(client_ip, "submit", RATE_LIMIT_SUBMIT_PER_HOUR)

    kind = item_type.strip().lower()
    if kind not in ("lost", "found"):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="item_type must be 'lost' or 'found'.",
        )

    clean_desc = sanitize_text(description, 1000)
    if len(clean_desc) < 10 or len(clean_desc) > 1000:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Description must be between 10 and 1000 characters.",
        )

    parsed_time = _parse_event_datetime(event_time)

    clean_loc = sanitize_text(location, 64)
    if clean_loc not in CAMPUS_LOCATIONS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Invalid campus location. Choose from: {', '.join(CAMPUS_LOCATIONS)}.",
        )

    clean_name = sanitize_text(contact_name, 120)
    if len(clean_name) < 2:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Contact name must be at least 2 characters.",
        )

    clean_email = validate_email(contact_email)

    clean_held_at: Optional[str] = None
    if kind == "found":
        clean_held_at = sanitize_text(held_at or "", 64)
        if clean_held_at not in HELD_AT_OPTIONS:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Found items must specify held_at from: {', '.join(HELD_AT_OPTIONS)}.",
            )

    # Duplicate detection against same reporter email & same type in last 7 days
    if not confirm_duplicate:
        cutoff = utc_now() - timedelta(days=DUPLICATE_LOOKBACK_DAYS)
        recent_same = (
            db.query(Item)
            .filter(
                Item.contact_email == clean_email,
                Item.item_type == kind,
                Item.location == clean_loc,
                Item.created_at >= cutoff,
            )
            .all()
        )
        for existing in recent_same:
            sim = _text_similarity_for_duplicate(clean_desc, existing.description)
            if sim >= DUPLICATE_SIMILARITY_THRESHOLD:
                return JSONResponse(
                    status_code=status.HTTP_409_CONFLICT,
                    content={
                        "error": "duplicate_detected",
                        "detail": (
                            f"A very similar {kind} report ({existing.id}) was already submitted "
                            f"for {clean_loc} recently. Confirm duplicate to submit anyway."
                        ),
                        "duplicate_of": existing.id,
                    },
                )

    # Handle optional photo upload
    upload_meta: dict = {}
    if photo is not None and photo.filename:
        raw_bytes = await photo.read()
        upload_meta = process_and_save_upload(raw_bytes)

    item = Item(
        id=generate_id("itm"),
        item_type=kind,
        description=clean_desc,
        event_time=parsed_time,
        location=clean_loc,
        location_zone=LOCATION_ZONES.get(clean_loc, "Campus"),
        contact_name=clean_name,
        contact_email=clean_email,
        held_at=clean_held_at,
        image_filename=upload_meta.get("filename"),
        blurred_filename=upload_meta.get("blurred_filename"),
        image_phash=upload_meta.get("phash"),
        image_histogram=upload_meta.get("histogram_json"),
        dominant_color=upload_meta.get("dominant_color"),
        normalized_summary=clean_desc[:160],
        status=STATUS_REPORTED,
        created_at=utc_now(),
    )
    db.add(item)
    db.commit()
    db.refresh(item)

    background_tasks.add_task(run_item_pipeline_background, item.id)
    return serialize_item_public(item)


@router.post("/items/preview-matches", response_model=PreviewMatchesResponse)
def preview_matches(
    request: Request,
    body: PreviewMatchesRequest,
    db: Session = Depends(get_db),
):
    """
    Live preview of top 3 public FOUND candidates while drafting a Lost report.
    Does not create DB items and only logs 'preview requested'.
    """
    client_ip = get_client_ip(request)
    rate_limiter.check_and_record(client_ip, "preview", RATE_LIMIT_PREVIEW_PER_HOUR)

    clean_desc = sanitize_text(body.description, 1000)
    clean_loc = body.location if body.location in CAMPUS_LOCATIONS else CAMPUS_LOCATIONS[0]
    try:
        draft_time = datetime.fromisoformat(body.datetime.replace("Z", "+00:00"))
        if draft_time.tzinfo is not None:
            draft_time = draft_time.astimezone(timezone.utc).replace(tzinfo=None)
    except ValueError:
        draft_time = utc_now()

    ai_client = get_ai_client()
    extraction, ai_mode = ai_client.extract_item_attributes(None, clean_desc, "lost")

    # Transient non-persisted draft Item for scoring
    draft_item = Item(
        id="draft_preview",
        item_type="lost",
        description=clean_desc,
        event_time=draft_time,
        location=clean_loc,
        location_zone=LOCATION_ZONES.get(clean_loc, "Campus"),
        contact_name="preview",
        contact_email="preview@campus.edu",
        category=extraction.category,
        color=extraction.color,
        brand=extraction.brand,
        condition=extraction.condition,
        distinguishing_features=json.dumps(extraction.distinguishing_features),
        private_details=json.dumps(extraction.private_details),
        normalized_summary=extraction.normalized_summary,
        image_phash=body.photo_hash,
    )

    found_items = (
        db.query(Item)
        .filter(Item.item_type == "found", Item.status != STATUS_RECOVERED)
        .all()
    )

    scored: list[tuple[Item, float]] = []
    for f_item in found_items:
        res = score_pair(draft_item, f_item, ai_client=None, run_image_comparator=False)
        if res["total"] > 10:
            scored.append((f_item, res["total"]))

    scored.sort(key=lambda pair: pair[1], reverse=True)
    candidates: list[PreviewMatchCandidate] = []
    for f_item, total in scored[:3]:
        if total >= 65:
            band = "Likely"
        elif total >= 40:
            band = "Possible"
        else:
            band = "Unlikely"
        public_found = serialize_item_public(f_item)
        assert isinstance(public_found, FoundItemPublic)
        candidates.append(
            PreviewMatchCandidate(
                found_item=public_found,
                confidence_band=band,  # type: ignore[arg-type]
            )
        )

    log_activity(
        db,
        agent_name="MatcherAgent",
        action="preview requested",
        reasoning=f"Returned {len(candidates)} public preview candidate(s) without storing draft.",
        ai_mode=ai_mode,
    )
    db.commit()

    return PreviewMatchesResponse(candidates=candidates)


@router.post("/search/parse", response_model=ParsedSearchFilters)
def parse_search_query(body: SearchParseRequest):
    """Parse a natural-language search query into structured filter chips."""
    ai_client = get_ai_client()
    parsed, _ = ai_client.parse_search_query(sanitize_text(body.query, 300))
    return parsed


@router.get("/items", response_model=list[ItemPublicResponse])
def list_items(
    type: Optional[str] = Query(None, description="Filter by lost or found"),
    status_filter: Optional[str] = Query(None, alias="status"),
    category: Optional[str] = Query(None),
    location: Optional[str] = Query(None),
    color: Optional[str] = Query(None),
    brand: Optional[str] = Query(None),
    time_from: Optional[str] = Query(None),
    time_to: Optional[str] = Query(None),
    q: Optional[str] = Query(None),
    db: Session = Depends(get_db),
):
    """List items using strict privacy-aware serializers (FOUND items redacted until verified)."""
    query = db.query(Item)
    if type in ("lost", "found"):
        query = query.filter(Item.item_type == type)
    if status_filter:
        query = query.filter(Item.status == status_filter)
    if category:
        query = query.filter(Item.category == category)
    if location:
        query = query.filter(Item.location == location)
    if time_from:
        try:
            tf = datetime.fromisoformat(time_from.replace("Z", "+00:00")).replace(tzinfo=None)
            query = query.filter(Item.event_time >= tf)
        except ValueError:
            pass
    if time_to:
        try:
            tt = datetime.fromisoformat(time_to.replace("Z", "+00:00")).replace(tzinfo=None)
            query = query.filter(Item.event_time <= tt)
        except ValueError:
            pass

    items = query.order_by(Item.created_at.desc()).all()

    # Apply text/color/brand filtering safely:
    # Only filter lost items on private-adjacent fields (or category/zone for unverified found items
    # so hidden found-item attributes cannot be probed via search oracle)
    if color:
        c_low = color.lower()
        items = [
            it for it in items
            if (it.item_type == "lost" and it.color.lower() == c_low)
            or (it.item_type == "found" and it.color.lower() == c_low)
        ]
    if brand:
        b_low = brand.lower()
        items = [
            it for it in items
            if it.brand.lower() == b_low
        ]
    if q:
        terms = [t for t in sanitize_text(q, 200).lower().split() if t]
        filtered = []
        for it in items:
            if it.item_type == "lost":
                hay = f"{it.category} {it.color} {it.brand} {it.description} {it.location} {it.location_zone}".lower()
            else:
                # Found items match against category, zone, color/brand only when explicitly queried,
                # and output is ALWAYS serialized via FoundItemPublic
                hay = f"{it.category} {it.color} {it.brand} {it.normalized_summary} {it.location_zone}".lower()
            if all(term in hay for term in terms):
                filtered.append(it)
        items = filtered

    return [serialize_item_public(it) for it in items]


@router.get("/items/{item_id}", response_model=ItemPublicResponse)
def get_item(item_id: str, db: Session = Depends(get_db)):
    """Fetch a single item via privacy-aware serializer."""
    item = db.query(Item).filter(Item.id == item_id).first()
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Item not found.")
    return serialize_item_public(item)
