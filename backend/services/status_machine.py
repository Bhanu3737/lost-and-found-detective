"""Strict status transition machine and match timeline recorder."""

from __future__ import annotations

from sqlalchemy.orm import Session

from backend.config import (
    STATUS_HANDOVER_SCHEDULED,
    STATUS_LOCKED,
    STATUS_MATCHED,
    STATUS_RECOVERED,
    STATUS_REJECTED,
    STATUS_REPORTED,
    STATUS_VERIFIED,
)
from backend.db import Match, MatchEvent, utc_now
from backend.services.activity_log import log_activity

VALID_MATCH_TRANSITIONS: dict[str, set[str]] = {
    STATUS_REPORTED: {STATUS_MATCHED, STATUS_REJECTED},
    STATUS_MATCHED: {STATUS_VERIFIED, STATUS_REJECTED, STATUS_LOCKED},
    STATUS_VERIFIED: {STATUS_HANDOVER_SCHEDULED, STATUS_RECOVERED, STATUS_REJECTED, STATUS_LOCKED},
    STATUS_HANDOVER_SCHEDULED: {STATUS_RECOVERED, STATUS_REJECTED, STATUS_LOCKED},
    STATUS_REJECTED: set(),
    STATUS_LOCKED: set(),
    STATUS_RECOVERED: set(),
}


class InvalidStatusTransitionError(ValueError):
    """Raised when attempting an illegal status transition."""


def record_match_event(
    db: Session,
    match_id: str,
    event_type: str,
    description: str,
    actor: str,
) -> MatchEvent:
    """Append a chronological event to the match timeline."""
    ev = MatchEvent(
        match_id=match_id,
        event_type=event_type,
        description=description,
        actor=actor,
        timestamp=utc_now(),
    )
    db.add(ev)
    db.flush()
    return ev


def can_transition(current_status: str, new_status: str) -> bool:
    """Check whether a transition from current_status to new_status is allowed."""
    return new_status in VALID_MATCH_TRANSITIONS.get(current_status, set())


def transition_match_status(
    db: Session,
    match: Match,
    new_status: str,
    actor: str,
    description: str,
    event_type: str | None = None,
    ai_mode: str = "mock",
) -> Match:
    """Validate and apply a status transition on a Match, recording timeline & activity logs."""
    current = match.status
    if not can_transition(current, new_status):
        raise InvalidStatusTransitionError(
            f"Invalid status transition from '{current}' to '{new_status}'."
        )

    match.status = new_status
    match.updated_at = utc_now()

    ev_type = event_type or new_status.lower().replace(" ", "_")
    record_match_event(db, match.id, ev_type, description, actor)
    log_activity(
        db,
        agent_name=actor,
        action=f"Status -> {new_status}",
        reasoning=description,
        item_id=match.lost_item_id,
        match_id=match.id,
        ai_mode=ai_mode,
    )
    db.flush()
    return match
