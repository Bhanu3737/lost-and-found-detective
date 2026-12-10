"""CoordinatorAgent: manages handover scheduling, outbox notifications, rejections, and recovery."""

from __future__ import annotations

import secrets
from datetime import timedelta
from typing import Any

from sqlalchemy.orm import Session

from backend.config import (
    HANDOVER_PLACES,
    STATUS_HANDOVER_SCHEDULED,
    STATUS_RECOVERED,
    STATUS_REJECTED,
)
from backend.db import Match, OutboxNotification, utc_now
from backend.services.activity_log import log_activity
from backend.services.status_machine import transition_match_status


class CoordinatorAgent:
    """Coordinates notifications, handover scheduling, recovery confirmation, and rejections."""

    def run(
        self,
        db: Session,
        action: str,
        match: Match,
        payload: dict[str, Any] | None = None,
    ) -> Match:
        """Single public entry method handling coordination actions."""
        if action == "match_found":
            return self._on_match_found(db, match)
        if action == "verified":
            return self._on_verified(db, match)
        if action == "confirm_recovery":
            code = (payload or {}).get("handover_code", "")
            return self._confirm_recovery(db, match, code)
        if action == "rejected":
            return self._on_rejected(db, match)
        raise ValueError(f"Unknown CoordinatorAgent action: {action}")

    def _on_match_found(self, db: Session, match: Match) -> Match:
        db.add(
            OutboxNotification(
                recipient_role="owner",
                recipient_email=match.lost_item.contact_email,
                subject=f"Potential Match Found ({match.lost_item.category})",
                body=(
                    f"Hello {match.lost_item.contact_name}, a found item in zone '{match.found_item.location_zone}' "
                    f"matched your lost {match.lost_item.category} report ({match.score_total:.0f}% confidence). "
                    f"Open Match {match.id} to complete ownership verification."
                ),
                item_id=match.lost_item_id,
                match_id=match.id,
                channel="email_simulated",
            )
        )
        log_activity(
            db,
            agent_name="CoordinatorAgent",
            action="Notified owner of potential match",
            reasoning=f"Queued simulated outbox notification for match {match.id} ({match.score_total:.0f}%).",
            item_id=match.lost_item_id,
            match_id=match.id,
            ai_mode="mock",
        )
        db.flush()
        return match

    def _on_verified(self, db: Session, match: Match) -> Match:
        held_at = match.found_item.held_at or ""
        if held_at in HANDOVER_PLACES:
            place = held_at
        else:
            place = HANDOVER_PLACES[0]  # Default public Library desk

        # Propose handover 24-48 hours out (next day + 28h)
        handover_time = (utc_now() + timedelta(hours=28)).replace(minute=0, second=0, microsecond=0)
        code = f"{secrets.randbelow(900000) + 100000}"

        match.handover_place = place
        match.handover_time = handover_time
        match.handover_code = code

        transition_match_status(
            db,
            match,
            STATUS_HANDOVER_SCHEDULED,
            actor="CoordinatorAgent",
            description=f"Proposed public handover at {place} for {handover_time.strftime('%Y-%m-%d %H:%M UTC')}.",
            event_type="handover_scheduled",
            ai_mode="mock",
        )
        match.lost_item.status = STATUS_HANDOVER_SCHEDULED
        match.found_item.status = STATUS_HANDOVER_SCHEDULED

        # Owner notification includes the 6-digit handover code (never includes finder email)
        db.add(
            OutboxNotification(
                recipient_role="owner",
                recipient_email=match.lost_item.contact_email,
                subject=f"Ownership Verified — Handover Scheduled ({match.id})",
                body=(
                    f"Hello {match.lost_item.contact_name}, your ownership of the {match.found_item.category} "
                    f"is verified! Handover location: {place} at {handover_time.strftime('%Y-%m-%d %H:%M UTC')}. "
                    f"Your 6-digit handover code is {code}. Present a photo ID at handover."
                ),
                item_id=match.lost_item_id,
                match_id=match.id,
                channel="email_simulated",
            )
        )
        # Finder notification omits owner's email and omits the 6-digit code
        db.add(
            OutboxNotification(
                recipient_role="finder",
                recipient_email=match.found_item.contact_email,
                subject=f"Owner Verified for Found {match.found_item.category} ({match.id})",
                body=(
                    f"Hello {match.found_item.contact_name}, the rightful owner has been verified via platform checks. "
                    f"Please bring/leave the item at {place} for {handover_time.strftime('%Y-%m-%d %H:%M UTC')}. "
                    f"Ask the owner for their 6-digit handover code to confirm recovery."
                ),
                item_id=match.found_item_id,
                match_id=match.id,
                channel="email_simulated",
            )
        )
        db.flush()
        return match

    def _confirm_recovery(self, db: Session, match: Match, code: str) -> Match:
        if not match.handover_code or code.strip() != match.handover_code:
            raise ValueError("Invalid 6-digit handover code.")

        match.recovered_at = utc_now()
        transition_match_status(
            db,
            match,
            STATUS_RECOVERED,
            actor="CoordinatorAgent",
            description="Finder confirmed handover with valid 6-digit code. Item recovered!",
            event_type="recovered",
            ai_mode="mock",
        )
        match.lost_item.status = STATUS_RECOVERED
        match.found_item.status = STATUS_RECOVERED

        db.add(
            OutboxNotification(
                recipient_role="owner",
                recipient_email=match.lost_item.contact_email,
                subject=f"Item Recovered ({match.id})",
                body=f"Your {match.lost_item.category} recovery has been confirmed via handover code.",
                item_id=match.lost_item_id,
                match_id=match.id,
                channel="in_app",
            )
        )
        db.flush()
        return match

    def _on_rejected(self, db: Session, match: Match) -> Match:
        transition_match_status(
            db,
            match,
            STATUS_REJECTED,
            actor="Owner",
            description="Owner reported 'This is not mine'; pair excluded from future matching.",
            event_type="rejected",
            ai_mode="mock",
        )
        db.add(
            OutboxNotification(
                recipient_role="finder",
                recipient_email=match.found_item.contact_email,
                subject=f"Match Closed ({match.id})",
                body=(
                    f"A candidate match for the found {match.found_item.category} was marked as 'not mine' "
                    f"by the claimant. The item remains active for future matching."
                ),
                item_id=match.found_item_id,
                match_id=match.id,
                channel="in_app",
            )
        )
        db.flush()
        return match
