"""Agent Activity Log persistence helper."""

from __future__ import annotations

from sqlalchemy.orm import Session

from backend.db import ActivityLog, utc_now


def log_activity(
    db: Session,
    agent_name: str,
    action: str,
    reasoning: str,
    item_id: str | None = None,
    match_id: str | None = None,
    ai_mode: str = "mock",
) -> ActivityLog:
    """Persist an agent action entry to the Activity Log."""
    entry = ActivityLog(
        timestamp=utc_now(),
        agent_name=agent_name,
        action=action,
        reasoning=reasoning,
        item_id=item_id,
        match_id=match_id,
        ai_mode=ai_mode,
    )
    db.add(entry)
    db.flush()
    return entry
