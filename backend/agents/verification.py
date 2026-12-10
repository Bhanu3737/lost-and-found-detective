"""VerificationAgent: generates private ownership challenges and grades attempts with trap detection."""

from __future__ import annotations

import json
from datetime import timedelta
from typing import Any

from sqlalchemy.orm import Session

from backend.ai.base import AIClient
from backend.config import (
    LOCKOUT_HOURS,
    MAX_VERIFICATION_ATTEMPTS,
    STATUS_LOCKED,
    STATUS_MATCHED,
    STATUS_VERIFIED,
    SUSPICIOUS_CLAIMANT_24H_LIMIT,
)
from backend.db import Item, Match, OutboxNotification, utc_now
from backend.services.activity_log import log_activity
from backend.services.status_machine import record_match_event, transition_match_status


def _safe_json_list(raw: str | None) -> list[str]:
    if not raw:
        return []
    try:
        val = json.loads(raw)
        return [str(x) for x in val] if isinstance(val, list) else []
    except Exception:
        return []


class VerificationAgent:
    """Generates non-leaking verification challenges and grades claimant responses."""

    def __init__(self, ai_client: AIClient) -> None:
        self._ai = ai_client

    def run(
        self,
        db: Session,
        match: Match,
        answers: list[dict[str, str]] | None = None,
    ) -> dict[str, Any]:
        """
        Single public entry method:
        - If answers is None: generates & persists verification questions if needed.
        - If answers is provided: evaluates claimant answers, updates attempts/status/risk.
        """
        if answers is None:
            return self._prepare_questions(db, match)
        return self._evaluate_answers(db, match, answers)

    def _item_dict(self, item: Item) -> dict[str, Any]:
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

    def _prepare_questions(self, db: Session, match: Match) -> dict[str, Any]:
        if match.questions_json:
            return {"questions": json.loads(match.questions_json), "generated": False}

        found_data = self._item_dict(match.found_item)
        lost_data = self._item_dict(match.lost_item)
        questions, ai_mode = self._ai.generate_verification_questions(found_data, lost_data)
        q_dicts = [q.model_dump() for q in questions]
        match.questions_json = json.dumps(q_dicts)
        match.updated_at = utc_now()

        record_match_event(
            db,
            match.id,
            "questions_sent",
            f"VerificationAgent prepared {len(q_dicts)} ownership questions.",
            "VerificationAgent",
        )
        log_activity(
            db,
            agent_name="VerificationAgent",
            action="Generated verification questions",
            reasoning=f"Prepared {len(q_dicts)} questions (including trap check) from redacted private details.",
            item_id=match.lost_item_id,
            match_id=match.id,
            ai_mode=ai_mode,
        )
        db.flush()
        return {"questions": q_dicts, "generated": True}

    def _check_suspicious_claimant(self, db: Session, match: Match) -> bool:
        """Flag claimants with >3 pending claims on different found items within 24h."""
        owner_email = match.lost_item.contact_email
        cutoff = utc_now() - timedelta(hours=24)
        recent_matches = (
            db.query(Match)
            .join(Item, Match.lost_item_id == Item.id)
            .filter(
                Item.contact_email == owner_email,
                Match.created_at >= cutoff,
                Match.status.in_([STATUS_MATCHED, STATUS_LOCKED]),
            )
            .all()
        )
        distinct_found = {m.found_item_id for m in recent_matches}
        if len(distinct_found) > SUSPICIOUS_CLAIMANT_24H_LIMIT:
            match.lost_item.flagged_suspicious = True
            match.manual_review_required = True
            log_activity(
                db,
                agent_name="VerificationAgent",
                action="Flagged suspicious claimant",
                reasoning=(
                    f"Claimant has {len(distinct_found)} pending claims on distinct found items within 24h "
                    f"(limit {SUSPICIOUS_CLAIMANT_24H_LIMIT})."
                ),
                item_id=match.lost_item_id,
                match_id=match.id,
                ai_mode="mock",
            )
            return True
        return False

    def _evaluate_answers(
        self,
        db: Session,
        match: Match,
        answers: list[dict[str, str]],
    ) -> dict[str, Any]:
        if not match.questions_json:
            self._prepare_questions(db, match)

        questions = json.loads(match.questions_json or "[]")
        found_data = self._item_dict(match.found_item)

        suspicious = self._check_suspicious_claimant(db, match)
        grade, ai_mode = self._ai.grade_verification(questions, answers, found_data)

        red_flags = list(grade.red_flags)
        risk_level = grade.risk_level
        if suspicious:
            red_flags.append("Excessive pending claims (>3 in 24h).")
            if risk_level == "low":
                risk_level = "medium"

        match.attempts_used += 1
        match.risk_level = risk_level
        match.red_flags_json = json.dumps(red_flags)
        match.last_grade_json = grade.model_dump_json()
        match.updated_at = utc_now()

        record_match_event(
            db,
            match.id,
            "attempt",
            f"Verification attempt {match.attempts_used}/{MAX_VERIFICATION_ATTEMPTS}: score {grade.score:.0f}%.",
            "VerificationAgent",
        )

        # High risk (trap failed + low score) triggers immediate Lock regardless of attempts left
        if risk_level == "high":
            match.manual_review_required = True
            match.locked_until = utc_now() + timedelta(hours=LOCKOUT_HOURS)
            transition_match_status(
                db,
                match,
                STATUS_LOCKED,
                actor="VerificationAgent",
                description="High-risk verification failure (trap question triggered); locked 24h for Security review.",
                event_type="locked",
                ai_mode=ai_mode,
            )
            match.lost_item.status = STATUS_LOCKED
            db.add(
                OutboxNotification(
                    recipient_role="security",
                    recipient_email="security@campus.edu",
                    subject=f"Security Review Required: Match {match.id}",
                    body=(
                        f"Match {match.id} was locked automatically due to high-risk verification answers. "
                        f"Manual review by Security office is required."
                    ),
                    item_id=match.lost_item_id,
                    match_id=match.id,
                    channel="in_app",
                )
            )
            db.flush()
            return {
                "passed": False,
                "score": grade.score,
                "status": match.status,
                "attempts_used": match.attempts_used,
                "attempts_remaining": 0,
                "manual_review_required": True,
                "feedback": grade.feedback,
            }

        if grade.passed and not suspicious:
            match.verified_at = utc_now()
            transition_match_status(
                db,
                match,
                STATUS_VERIFIED,
                actor="VerificationAgent",
                description=f"Ownership verified on attempt {match.attempts_used} (score {grade.score:.0f}%).",
                event_type="verified",
                ai_mode=ai_mode,
            )
            match.lost_item.status = STATUS_VERIFIED
            match.found_item.status = STATUS_VERIFIED
            db.flush()
            return {
                "passed": True,
                "score": grade.score,
                "status": match.status,
                "attempts_used": match.attempts_used,
                "attempts_remaining": max(0, MAX_VERIFICATION_ATTEMPTS - match.attempts_used),
                "manual_review_required": match.manual_review_required,
                "feedback": grade.feedback,
            }

        # Failed attempt (non-high-risk): check attempt ceiling
        if match.attempts_used >= MAX_VERIFICATION_ATTEMPTS:
            match.manual_review_required = True
            match.locked_until = utc_now() + timedelta(hours=LOCKOUT_HOURS)
            transition_match_status(
                db,
                match,
                STATUS_LOCKED,
                actor="VerificationAgent",
                description=(
                    f"Maximum verification attempts ({MAX_VERIFICATION_ATTEMPTS}) reached; "
                    "locked for 24h and flagged for manual review by Security office."
                ),
                event_type="locked",
                ai_mode=ai_mode,
            )
            match.lost_item.status = STATUS_LOCKED
            db.add(
                OutboxNotification(
                    recipient_role="security",
                    recipient_email="security@campus.edu",
                    subject=f"Manual Review Required: Match {match.id}",
                    body=(
                        f"Match {match.id} reached {MAX_VERIFICATION_ATTEMPTS} failed verification attempts "
                        f"and is locked for 24 hours for Security office review."
                    ),
                    item_id=match.lost_item_id,
                    match_id=match.id,
                    channel="in_app",
                )
            )
        else:
            log_activity(
                db,
                agent_name="VerificationAgent",
                action="Verification attempt failed",
                reasoning=(
                    f"Attempt {match.attempts_used}/{MAX_VERIFICATION_ATTEMPTS} scored {grade.score:.0f}% "
                    f"(below pass threshold)."
                ),
                item_id=match.lost_item_id,
                match_id=match.id,
                ai_mode=ai_mode,
            )

        db.flush()
        return {
            "passed": False,
            "score": grade.score,
            "status": match.status,
            "attempts_used": match.attempts_used,
            "attempts_remaining": max(0, MAX_VERIFICATION_ATTEMPTS - match.attempts_used),
            "manual_review_required": match.manual_review_required,
            "feedback": (
                "Maximum attempts reached. Match locked for 24 hours and flagged for manual review by Security office."
                if match.status == STATUS_LOCKED
                else grade.feedback
            ),
        }
