"""System routes: health, stats, hotspots, activity log, outbox, security review, and demo reset."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from backend.ai import get_ai_client
from backend.config import (
    APP_VERSION,
    MATCH_THRESHOLD,
    UPLOAD_DIR,
    get_ai_mode,
    is_demo_mode,
)
from backend.db import (
    ActivityLog,
    Base,
    Match,
    OutboxNotification,
    engine,
    get_db,
)
from backend.schemas import (
    ActivityLogResponse,
    HealthResponse,
    HotspotsResponse,
    OutboxNotificationResponse,
    SecurityFlaggedMatchResponse,
    StatsResponse,
)
from backend.security import rate_limiter
from backend.services.stats import compute_hotspots, compute_stats

router = APIRouter(prefix="/api", tags=["System & Analytics"])


@router.get("/health", response_model=HealthResponse)
def health_check():
    """Return runtime mode (mock or gemini), version, and matching threshold."""
    return HealthResponse(
        status="ok",
        mode=get_ai_mode(),  # type: ignore[arg-type]
        version=APP_VERSION,
        threshold=MATCH_THRESHOLD,
        demo_mode=is_demo_mode(),
    )


@router.get("/stats", response_model=StatsResponse)
def get_stats(db: Session = Depends(get_db)):
    """Return overall campus lost-and-found metrics."""
    return compute_stats(db)


@router.get("/stats/hotspots", response_model=HotspotsResponse)
def get_hotspots(db: Session = Depends(get_db)):
    """Return per-location hotspot aggregation, top categories, peak hours, and AI insight."""
    return compute_hotspots(db, get_ai_client())


@router.get("/notifications", response_model=list[OutboxNotificationResponse])
def list_notifications(db: Session = Depends(get_db)):
    """Return simulated outbox notifications with raw email addresses omitted."""
    rows = db.query(OutboxNotification).order_by(OutboxNotification.id.desc()).limit(100).all()
    return [OutboxNotificationResponse.from_orm_notification(r) for r in rows]


@router.get("/activity-log", response_model=list[ActivityLogResponse])
def list_activity_log(
    since: Optional[str] = Query(None, description="ISO timestamp or numeric log ID"),
    agent: Optional[str] = Query(None, description="Filter by agent name"),
    db: Session = Depends(get_db),
):
    """Return agent activity log entries, optionally filtered by timestamp/ID and agent."""
    query = db.query(ActivityLog)
    if agent:
        query = query.filter(ActivityLog.agent_name == agent)
    if since:
        if since.isdigit():
            query = query.filter(ActivityLog.id > int(since))
        else:
            try:
                dt = datetime.fromisoformat(since.replace("Z", "+00:00")).replace(tzinfo=None)
                query = query.filter(ActivityLog.timestamp > dt)
            except ValueError:
                pass
    rows = query.order_by(ActivityLog.id.desc()).limit(150).all()
    return [ActivityLogResponse.from_orm_log(r) for r in rows]


@router.get("/security/reviews", response_model=list[SecurityFlaggedMatchResponse])
def list_security_reviews(db: Session = Depends(get_db)):
    """Security-only view of flagged/high-risk matches and red-flag reasons."""
    flagged = (
        db.query(Match)
        .filter((Match.manual_review_required == True) | (Match.risk_level != "low"))  # noqa: E712
        .order_by(Match.updated_at.desc())
        .all()
    )
    out: list[SecurityFlaggedMatchResponse] = []
    for m in flagged:
        try:
            flags = json.loads(m.red_flags_json or "[]")
        except Exception:
            flags = []
        out.append(
            SecurityFlaggedMatchResponse(
                match_id=m.id,
                status=m.status,
                risk_level=m.risk_level,
                red_flags=[str(x) for x in flags],
                manual_review_required=m.manual_review_required,
                attempts_used=m.attempts_used,
                updated_at=m.updated_at,
            )
        )
    return out


@router.post("/demo/reset")
def reset_demo():
    """Reset the database and reseed realistic demo data (enabled only when DEMO_MODE=1)."""
    if not is_demo_mode():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Demo reset is disabled (DEMO_MODE!=1).",
        )

    rate_limiter.reset()
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)

    upload_path = Path(UPLOAD_DIR)
    if upload_path.exists():
        for f in upload_path.iterdir():
            if f.is_file() and f.name != ".gitkeep":
                try:
                    f.unlink()
                except OSError:
                    pass

    from scripts.seed import seed_database

    summary = seed_database(reset=False)
    return {"status": "ok", "message": "Demo database reset and reseeded.", **summary}
