"""Match listing, verification, rejection, timeline, recovery, and receipt routes."""

from __future__ import annotations

import html
import json
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from backend.agents import CoordinatorAgent, VerificationAgent, VisionVerifierAgent
from backend.ai import get_ai_client
from backend.config import (
    MAX_VERIFICATION_ATTEMPTS,
    RATE_LIMIT_VERIFY_PER_HOUR,
    STATUS_HANDOVER_SCHEDULED,
    STATUS_LOCKED,
    STATUS_RECOVERED,
    STATUS_REJECTED,
    STATUS_VERIFIED,
    VERIFIED_OR_LATER_STATUSES,
)
from backend.db import Match, MatchEvent, get_db, utc_now
from backend.schemas import (
    ConfirmRecoveryRequest,
    DetectiveReportPublic,
    MatchEventResponse,
    MatchResponse,
    QuestionsResponse,
    VerificationQuestionPublic,
    VerifyRequest,
    VerifyResponse,
    serialize_match,
)
from backend.security import get_client_ip, rate_limiter

router = APIRouter(prefix="/api", tags=["Matches & Verification"])


def _get_match_or_404(db: Session, match_id: str) -> Match:
    match = db.query(Match).filter(Match.id == match_id).first()
    if match is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Match not found.")
    return match


@router.get("/matches", response_model=list[MatchResponse])
def list_matches(
    status_filter: Optional[str] = Query(None, alias="status"),
    item_id: Optional[str] = Query(None),
    db: Session = Depends(get_db),
):
    """List candidate matches with privacy-aware found-item serialization."""
    query = db.query(Match)
    if status_filter:
        query = query.filter(Match.status == status_filter)
    if item_id:
        query = query.filter((Match.lost_item_id == item_id) | (Match.found_item_id == item_id))
    matches = query.order_by(Match.score_total.desc(), Match.created_at.desc()).all()
    return [serialize_match(m, MAX_VERIFICATION_ATTEMPTS) for m in matches]


@router.get("/matches/{match_id}", response_model=MatchResponse)
def get_match(match_id: str, db: Session = Depends(get_db)):
    """Get details for a single match."""
    match = _get_match_or_404(db, match_id)
    return serialize_match(match, MAX_VERIFICATION_ATTEMPTS)


@router.get("/matches/{match_id}/questions", response_model=QuestionsResponse)
def get_verification_questions(match_id: str, db: Session = Depends(get_db)):
    """Return non-leaking verification questions for a match."""
    match = _get_match_or_404(db, match_id)

    ai_client = get_ai_client()
    verifier = VerificationAgent(ai_client)
    res = verifier.run(db, match, answers=None)
    db.commit()

    raw_questions = res["questions"]
    public_questions = [
        VerificationQuestionPublic(
            id=str(q["id"]),
            prompt=str(q["prompt"]),
            question_type=q["question_type"],
            options=q.get("options"),
        )
        for q in raw_questions
    ]

    return QuestionsResponse(
        match_id=match.id,
        status=match.status,
        attempts_used=match.attempts_used,
        attempts_remaining=max(0, MAX_VERIFICATION_ATTEMPTS - match.attempts_used),
        locked_until=match.locked_until,
        questions=public_questions,
    )


@router.post("/matches/{match_id}/verify", response_model=VerifyResponse)
def verify_match(
    match_id: str,
    body: VerifyRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    """Grade verification answers, unlock details on pass, or lock after 3 failures / high risk."""
    client_ip = get_client_ip(request)
    rate_limiter.check_and_record(client_ip, "verify", RATE_LIMIT_VERIFY_PER_HOUR)

    match = _get_match_or_404(db, match_id)
    if match.status == STATUS_LOCKED:
        if match.locked_until and match.locked_until > utc_now():
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Match is locked for 24 hours and flagged for manual review by Security office.",
            )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Match is locked for manual review by Security office.",
        )

    if match.status in (STATUS_REJECTED, STATUS_RECOVERED):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot verify a match with status '{match.status}'.",
        )
    if match.status in (STATUS_VERIFIED, STATUS_HANDOVER_SCHEDULED):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Match is already verified.",
        )

    ai_client = get_ai_client()
    verifier = VerificationAgent(ai_client)
    result = verifier.run(db, match, answers=[a.model_dump() for a in body.answers])

    if result["passed"]:
        CoordinatorAgent().run(db, "verified", match)

    db.commit()
    db.refresh(match)

    return VerifyResponse(
        match_id=match.id,
        passed=bool(result["passed"]),
        score=float(result["score"]),
        status=match.status,
        attempts_used=match.attempts_used,
        attempts_remaining=int(result["attempts_remaining"]),
        manual_review_required=match.manual_review_required,
        feedback=str(result["feedback"]),
        match=serialize_match(match, MAX_VERIFICATION_ATTEMPTS),
    )


@router.post("/matches/{match_id}/reject", response_model=MatchResponse)
def reject_match(match_id: str, db: Session = Depends(get_db)):
    """Mark a candidate match as 'This is not mine' (Rejected)."""
    match = _get_match_or_404(db, match_id)
    if match.status in (STATUS_REJECTED, STATUS_RECOVERED, STATUS_LOCKED):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot reject a match with status '{match.status}'.",
        )

    CoordinatorAgent().run(db, "rejected", match)
    db.commit()
    db.refresh(match)
    return serialize_match(match, MAX_VERIFICATION_ATTEMPTS)


@router.post("/matches/{match_id}/confirm-recovery", response_model=MatchResponse)
def confirm_recovery(
    match_id: str,
    body: ConfirmRecoveryRequest,
    db: Session = Depends(get_db),
):
    """Confirm physical handover using the 6-digit handover code."""
    match = _get_match_or_404(db, match_id)
    if match.status not in (STATUS_VERIFIED, STATUS_HANDOVER_SCHEDULED):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot confirm recovery when match status is '{match.status}'.",
        )

    try:
        CoordinatorAgent().run(db, "confirm_recovery", match, {"handover_code": body.handover_code})
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    db.commit()
    db.refresh(match)
    return serialize_match(match, MAX_VERIFICATION_ATTEMPTS)


@router.post("/matches/{match_id}/vision-check", response_model=DetectiveReportPublic)
def run_vision_check(
    match_id: str,
    request: Request,
    db: Session = Depends(get_db),
):
    """Run VisionVerifierAgent ('Detective') on a match; redacts features before verification."""
    client_ip = get_client_ip(request)
    rate_limiter.check_and_record(client_ip, "verify", RATE_LIMIT_VERIFY_PER_HOUR)

    match = _get_match_or_404(db, match_id)
    report = VisionVerifierAgent(get_ai_client()).run(db, match)
    db.commit()
    return report


@router.get("/matches/{match_id}/timeline", response_model=list[MatchEventResponse])
def get_match_timeline(match_id: str, db: Session = Depends(get_db)):
    """Return chronological timeline events for a match."""
    _get_match_or_404(db, match_id)
    events = (
        db.query(MatchEvent)
        .filter(MatchEvent.match_id == match_id)
        .order_by(MatchEvent.id.asc())
        .all()
    )
    return [MatchEventResponse.from_orm_event(ev) for ev in events]


@router.get("/matches/{match_id}/receipt", response_class=HTMLResponse)
def get_handover_receipt(match_id: str, db: Session = Depends(get_db)):
    """Return a printable, QR-free HTML handover receipt (only after verification)."""
    match = _get_match_or_404(db, match_id)
    if match.status not in VERIFIED_OR_LATER_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Handover receipt is only available after ownership verification.",
        )

    safe_match_id = html.escape(match.id)
    safe_category = html.escape(match.found_item.category)
    safe_place = html.escape(match.handover_place or "Library desk")
    safe_time = html.escape(
        match.handover_time.strftime("%Y-%m-%d %H:%M UTC") if match.handover_time else "Scheduled"
    )
    safe_code = html.escape(match.handover_code or "------")
    safe_status = html.escape(match.status)

    page = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Handover Receipt - {safe_match_id}</title>
  <style>
    body {{
      font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
      margin: 2rem auto;
      max-width: 640px;
      padding: 1.5rem;
      color: #111827;
      background: #ffffff;
    }}
    .receipt {{
      border: 2px solid #1f2937;
      border-radius: 12px;
      padding: 2rem;
    }}
    .header {{
      display: flex;
      justify-content: space-between;
      align-items: center;
      border-bottom: 1px solid #d1d5db;
      padding-bottom: 1rem;
      margin-bottom: 1.5rem;
    }}
    h1 {{ font-size: 1.35rem; margin: 0; }}
    .badge {{
      background: #dcfce7;
      color: #166534;
      padding: 0.25rem 0.75rem;
      border-radius: 999px;
      font-weight: 600;
      font-size: 0.85rem;
    }}
    dl {{ display: grid; grid-template-columns: 160px 1fr; gap: 0.75rem 1rem; margin: 0; }}
    dt {{ font-weight: 600; color: #4b5563; }}
    dd {{ margin: 0; font-weight: 500; }}
    .code-box {{
      margin: 1.5rem 0;
      padding: 1rem;
      background: #f3f4f6;
      border: 1px dashed #374151;
      border-radius: 8px;
      text-align: center;
    }}
    .code-label {{ font-size: 0.85rem; color: #4b5563; text-transform: uppercase; letter-spacing: 0.06em; }}
    .code-value {{ font-size: 2rem; font-weight: 800; letter-spacing: 0.25em; margin-top: 0.25rem; }}
    .notice {{
      background: #fef3c7;
      border-left: 4px solid #d97706;
      padding: 0.75rem 1rem;
      font-weight: 600;
      margin-bottom: 1.5rem;
    }}
    .actions {{ text-align: right; }}
    button {{
      background: #1d4ed8;
      color: #ffffff;
      border: none;
      padding: 0.65rem 1.25rem;
      border-radius: 8px;
      font-size: 0.95rem;
      font-weight: 600;
      cursor: pointer;
    }}
    @media print {{
      .actions {{ display: none; }}
      body {{ margin: 0; padding: 0; }}
      .receipt {{ border: 1px solid #000; }}
    }}
  </style>
</head>
<body>
  <main class="receipt">
    <div class="header">
      <div>
        <h1>Lost &amp; Found Detective — Handover Receipt</h1>
        <small>Verified Campus Recovery Voucher</small>
      </div>
      <span class="badge">{safe_status}</span>
    </div>
    <dl>
      <dt>Match ID</dt><dd>{safe_match_id}</dd>
      <dt>Item Category</dt><dd>{safe_category}</dd>
      <dt>Handover Place</dt><dd>{safe_place}</dd>
      <dt>Handover Time</dt><dd>{safe_time}</dd>
    </dl>
    <div class="code-box">
      <div class="code-label">6-Digit Verification Handover Code (Owner Only)</div>
      <div class="code-value">{safe_code}</div>
    </div>
    <p class="notice">Present a photo ID at handover. Share the 6-digit code with the finder/desk staff only in person to confirm recovery.</p>
    <div class="actions">
      <button type="button" onclick="window.print()">Print / Save as PDF</button>
    </div>
  </main>
</body>
</html>"""
    return HTMLResponse(content=page, status_code=status.HTTP_200_OK)
