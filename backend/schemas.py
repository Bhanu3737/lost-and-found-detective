"""Pydantic v2 schemas and strict privacy-aware serializers."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Literal, Optional
from pydantic import BaseModel, Field

from backend.config import VERIFIED_OR_LATER_STATUSES
from backend.db import ActivityLog, Item, Match, MatchEvent, OutboxNotification


def _safe_json_list(raw: str | None) -> list[str]:
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
        return [str(x) for x in parsed] if isinstance(parsed, list) else []
    except Exception:
        return []


def _safe_json_dict(raw: str | None) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        return {}


# --- AI Output Schemas ---

class IntakeExtraction(BaseModel):
    category: str
    color: str
    brand: str
    condition: str
    distinguishing_features: list[str] = Field(default_factory=list)
    private_details: list[str] = Field(default_factory=list)
    normalized_summary: str
    extraction_confidence: float = Field(ge=0.0, le=1.0)


class ImageComparisonResult(BaseModel):
    same_object: Literal["yes", "likely", "no"]
    confidence: float = Field(ge=0.0, le=1.0)
    matching_features: list[str] = Field(default_factory=list)
    differing_features: list[str] = Field(default_factory=list)
    reasoning: str


class VerificationQuestionInternal(BaseModel):
    id: str
    prompt: str
    question_type: Literal["mcq", "text"]
    options: Optional[list[str]] = None
    correct_answer: str
    expected_keywords: list[str] = Field(default_factory=list)
    is_trap: bool = False
    source: str = "verification"


class DetectiveReportPublic(BaseModel):
    verdict: Literal["same", "likely_same", "different"]
    confidence: float = Field(ge=0.0, le=100.0)
    matching_features: list[str] = Field(default_factory=list)
    differing_features: list[str] = Field(default_factory=list)
    reasoning: str
    mode: str


class VerificationGradeResult(BaseModel):
    score: float = Field(ge=0.0, le=100.0)
    passed: bool
    red_flags: list[str] = Field(default_factory=list)
    risk_level: Literal["low", "medium", "high"]
    feedback: str


class ParsedSearchFilters(BaseModel):
    category: Optional[str] = None
    color: Optional[str] = None
    brand: Optional[str] = None
    location: Optional[str] = None
    time_from: Optional[str] = None
    time_to: Optional[str] = None
    type: Optional[Literal["lost", "found"]] = None
    keywords: list[str] = Field(default_factory=list)


# --- API Request / Response Models ---

class ErrorResponse(BaseModel):
    error: str
    detail: str
    duplicate_of: Optional[str] = None


class LostItemPublic(BaseModel):
    id: str
    item_type: Literal["lost"] = "lost"
    category: str
    color: str
    brand: str
    condition: str
    description: str
    normalized_summary: str
    distinguishing_features: list[str]
    location: str
    location_zone: str
    event_time: datetime
    image_url: Optional[str] = None
    status: str
    created_at: datetime


class FoundItemPublic(BaseModel):
    """Privacy-redacted public view of a FOUND item prior to verification."""

    id: str
    item_type: Literal["found"] = "found"
    category: str
    location_zone: str
    event_time: datetime
    blurred_thumbnail_url: Optional[str] = None
    status: str
    created_at: datetime


class FoundItemUnlocked(BaseModel):
    """Unlocked view of a FOUND item after verification (still omits email)."""

    id: str
    item_type: Literal["found"] = "found"
    category: str
    color: str
    brand: str
    condition: str
    description: str
    normalized_summary: str
    distinguishing_features: list[str]
    private_details: list[str]
    location: str
    location_zone: str
    held_at: Optional[str] = None
    event_time: datetime
    image_url: Optional[str] = None
    blurred_thumbnail_url: Optional[str] = None
    status: str
    created_at: datetime


ItemPublicResponse = LostItemPublic | FoundItemPublic


def serialize_item_public(item: Item) -> LostItemPublic | FoundItemPublic:
    """Serialize any item for public APIs, strictly redacting FOUND items."""
    if item.item_type == "found":
        return FoundItemPublic(
            id=item.id,
            item_type="found",
            category=item.category,
            location_zone=item.location_zone,
            event_time=item.event_time,
            blurred_thumbnail_url=f"/uploads/{item.blurred_filename}" if item.blurred_filename else None,
            status=item.status,
            created_at=item.created_at,
        )
    return LostItemPublic(
        id=item.id,
        item_type="lost",
        category=item.category,
        color=item.color,
        brand=item.brand,
        condition=item.condition,
        description=item.description,
        normalized_summary=item.normalized_summary,
        distinguishing_features=_safe_json_list(item.distinguishing_features),
        location=item.location,
        location_zone=item.location_zone,
        event_time=item.event_time,
        image_url=f"/uploads/{item.image_filename}" if item.image_filename else None,
        status=item.status,
        created_at=item.created_at,
    )


def serialize_found_item_for_match(item: Item, match_status: str) -> FoundItemPublic | FoundItemUnlocked:
    """Serialize a found item in a match context: redacted unless match is Verified or later."""
    if match_status not in VERIFIED_OR_LATER_STATUSES:
        return FoundItemPublic(
            id=item.id,
            item_type="found",
            category=item.category,
            location_zone=item.location_zone,
            event_time=item.event_time,
            blurred_thumbnail_url=f"/uploads/{item.blurred_filename}" if item.blurred_filename else None,
            status=item.status,
            created_at=item.created_at,
        )
    return FoundItemUnlocked(
        id=item.id,
        item_type="found",
        category=item.category,
        color=item.color,
        brand=item.brand,
        condition=item.condition,
        description=item.description,
        normalized_summary=item.normalized_summary,
        distinguishing_features=_safe_json_list(item.distinguishing_features),
        private_details=_safe_json_list(item.private_details),
        location=item.location,
        location_zone=item.location_zone,
        held_at=item.held_at,
        event_time=item.event_time,
        image_url=f"/uploads/{item.image_filename}" if item.image_filename else None,
        blurred_thumbnail_url=f"/uploads/{item.blurred_filename}" if item.blurred_filename else None,
        status=item.status,
        created_at=item.created_at,
    )


class ScoreBreakdown(BaseModel):
    text: float
    image: float
    time: float
    location: float
    total: float


class ImageComparePublic(BaseModel):
    same_object: str
    confidence: float
    matching_features: list[str] = Field(default_factory=list)
    differing_features: list[str] = Field(default_factory=list)
    reasoning: str


class HandoverDetails(BaseModel):
    handover_place: str
    handover_time: datetime
    handover_code: str


class MatchResponse(BaseModel):
    id: str
    lost_item_id: str
    found_item_id: str
    status: str
    scores: ScoreBreakdown
    explanation: str
    image_compare: Optional[ImageComparePublic] = None
    detective_report: Optional[DetectiveReportPublic] = None
    attempts_used: int
    attempts_remaining: int
    locked_until: Optional[datetime] = None
    manual_review_required: bool
    lost_item: LostItemPublic
    found_item: FoundItemPublic | FoundItemUnlocked
    handover: Optional[HandoverDetails] = None
    created_at: datetime
    updated_at: datetime


def serialize_detective_report(raw_detective: dict[str, Any], is_unlocked: bool) -> DetectiveReportPublic:
    """Serialize detective report while redacting found-item features before verification."""
    verdict_raw = str(raw_detective.get("verdict", "likely_same"))
    if verdict_raw not in ("same", "likely_same", "different"):
        verdict_raw = "likely_same"
    confidence = round(min(100.0, max(0.0, float(raw_detective.get("confidence", 0.0)))), 1)
    mode = str(raw_detective.get("mode", "mock"))
    if is_unlocked:
        return DetectiveReportPublic(
            verdict=verdict_raw,  # type: ignore[arg-type]
            confidence=confidence,
            matching_features=[str(x) for x in raw_detective.get("matching_features", [])],
            differing_features=[str(x) for x in raw_detective.get("differing_features", [])],
            reasoning=str(raw_detective.get("reasoning", "")),
            mode=mode,
        )
    return DetectiveReportPublic(
        verdict=verdict_raw,  # type: ignore[arg-type]
        confidence=confidence,
        matching_features=[],
        differing_features=[],
        reasoning="Visual detective check completed; detailed features unlock after ownership verification.",
        mode=mode,
    )


def serialize_match(match: Match, max_attempts: int = 3) -> MatchResponse:
    """Serialize a Match while enforcing pre-verification privacy for found item & image comparison."""
    is_unlocked = match.status in VERIFIED_OR_LATER_STATUSES
    raw_compare = _safe_json_dict(match.image_compare_json)
    img_cmp: Optional[ImageComparePublic] = None
    if raw_compare and ("same_object" in raw_compare or "confidence" in raw_compare):
        if is_unlocked:
            img_cmp = ImageComparePublic(
                same_object=str(raw_compare.get("same_object", "likely")),
                confidence=float(raw_compare.get("confidence", 0.0)),
                matching_features=[str(x) for x in raw_compare.get("matching_features", [])],
                differing_features=[str(x) for x in raw_compare.get("differing_features", [])],
                reasoning=str(raw_compare.get("reasoning", "")),
            )
        else:
            # Redact detailed features before verification to protect found-item privacy
            img_cmp = ImageComparePublic(
                same_object=str(raw_compare.get("same_object", "likely")),
                confidence=float(raw_compare.get("confidence", 0.0)),
                matching_features=[],
                differing_features=[],
                reasoning="Visual similarity evaluated; detailed object features unlock after ownership verification.",
            )

    detective_rep: Optional[DetectiveReportPublic] = None
    raw_detective = raw_compare.get("detective") if isinstance(raw_compare.get("detective"), dict) else None
    if raw_detective:
        detective_rep = serialize_detective_report(raw_detective, is_unlocked)

    handover: Optional[HandoverDetails] = None
    if is_unlocked and match.handover_place and match.handover_time and match.handover_code:
        handover = HandoverDetails(
            handover_place=match.handover_place,
            handover_time=match.handover_time,
            handover_code=match.handover_code,
        )

    return MatchResponse(
        id=match.id,
        lost_item_id=match.lost_item_id,
        found_item_id=match.found_item_id,
        status=match.status,
        scores=ScoreBreakdown(
            text=round(match.score_text, 3),
            image=round(match.score_image, 3),
            time=round(match.score_time, 3),
            location=round(match.score_location, 3),
            total=round(match.score_total, 2),
        ),
        explanation=match.explanation,
        image_compare=img_cmp,
        detective_report=detective_rep,
        attempts_used=match.attempts_used,
        attempts_remaining=max(0, max_attempts - match.attempts_used),
        locked_until=match.locked_until,
        manual_review_required=match.manual_review_required,
        lost_item=serialize_item_public(match.lost_item),  # type: ignore[arg-type]
        found_item=serialize_found_item_for_match(match.found_item, match.status),
        handover=handover,
        created_at=match.created_at,
        updated_at=match.updated_at,
    )


class VerificationQuestionPublic(BaseModel):
    id: str
    prompt: str
    question_type: Literal["mcq", "text"]
    options: Optional[list[str]] = None


class QuestionsResponse(BaseModel):
    match_id: str
    status: str
    attempts_used: int
    attempts_remaining: int
    locked_until: Optional[datetime] = None
    questions: list[VerificationQuestionPublic]


class AnswerSubmission(BaseModel):
    question_id: str
    answer: str = Field(min_length=1, max_length=500)


class VerifyRequest(BaseModel):
    answers: list[AnswerSubmission] = Field(min_length=1, max_length=10)


class VerifyResponse(BaseModel):
    match_id: str
    passed: bool
    score: float
    status: str
    attempts_used: int
    attempts_remaining: int
    manual_review_required: bool
    feedback: str
    match: MatchResponse


class ConfirmRecoveryRequest(BaseModel):
    handover_code: str = Field(min_length=6, max_length=6)


class MatchEventResponse(BaseModel):
    id: int
    match_id: str
    event_type: str
    description: str
    actor: str
    timestamp: datetime

    @classmethod
    def from_orm_event(cls, ev: MatchEvent) -> "MatchEventResponse":
        return cls(
            id=ev.id,
            match_id=ev.match_id,
            event_type=ev.event_type,
            description=ev.description,
            actor=ev.actor,
            timestamp=ev.timestamp,
        )


class ActivityLogResponse(BaseModel):
    id: int
    timestamp: datetime
    agent_name: str
    action: str
    reasoning: str
    item_id: Optional[str] = None
    match_id: Optional[str] = None
    ai_mode: str

    @classmethod
    def from_orm_log(cls, row: ActivityLog) -> "ActivityLogResponse":
        return cls(
            id=row.id,
            timestamp=row.timestamp,
            agent_name=row.agent_name,
            action=row.action,
            reasoning=row.reasoning,
            item_id=row.item_id,
            match_id=row.match_id,
            ai_mode=row.ai_mode,
        )


class OutboxNotificationResponse(BaseModel):
    id: int
    created_at: datetime
    recipient_role: str
    recipient_label: str
    subject: str
    body: str
    item_id: Optional[str] = None
    match_id: Optional[str] = None
    channel: str

    @classmethod
    def from_orm_notification(cls, row: OutboxNotification) -> "OutboxNotificationResponse":
        # Never expose raw user email addresses in API responses
        role_labels = {
            "owner": "Owner (via platform outbox)",
            "finder": "Finder (via platform outbox)",
            "security": "Campus Security Office",
        }
        return cls(
            id=row.id,
            created_at=row.created_at,
            recipient_role=row.recipient_role,
            recipient_label=role_labels.get(row.recipient_role, "User (via platform outbox)"),
            subject=row.subject,
            body=row.body,
            item_id=row.item_id,
            match_id=row.match_id,
            channel=row.channel,
        )


class SearchParseRequest(BaseModel):
    query: str = Field(min_length=1, max_length=300)


class PreviewMatchesRequest(BaseModel):
    description: str = Field(min_length=3, max_length=1000)
    location: str
    datetime: str
    photo_hash: Optional[str] = None


class PreviewMatchCandidate(BaseModel):
    found_item: FoundItemPublic
    confidence_band: Literal["Likely", "Possible", "Unlikely"]


class PreviewMatchesResponse(BaseModel):
    candidates: list[PreviewMatchCandidate]


class StatsResponse(BaseModel):
    total_lost: int
    total_found: int
    total_matches: int
    recovered_count: int
    avg_match_confidence: float
    recovery_rate: float


class LocationHotspot(BaseModel):
    location: str
    zone: str
    lost_count: int
    found_count: int
    recovered_count: int
    recovery_rate: float
    peak_hour: Optional[int] = None


class CategoryCount(BaseModel):
    category: str
    count: int


class HourCount(BaseModel):
    hour: int
    count: int


class HotspotsResponse(BaseModel):
    locations: list[LocationHotspot]
    top_categories: list[CategoryCount]
    hourly_distribution: list[HourCount]
    ai_insight: str
    ai_mode: str


class HealthResponse(BaseModel):
    status: str
    mode: Literal["mock", "gemini"]
    version: str
    threshold: float
    demo_mode: bool


class SecurityFlaggedMatchResponse(BaseModel):
    match_id: str
    status: str
    risk_level: str
    red_flags: list[str]
    manual_review_required: bool
    attempts_used: int
    updated_at: datetime
