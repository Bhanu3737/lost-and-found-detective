"""Multi-agent orchestration pipeline (Intake -> Matcher -> Verification -> Coordinator)."""

from __future__ import annotations

from pathlib import Path
from sqlalchemy.orm import Session

from backend.agents import CoordinatorAgent, IntakeAgent, MatcherAgent, VerificationAgent
from backend.ai import get_ai_client
from backend.config import MATCH_THRESHOLD, UPLOAD_DIR
from backend.db import Item, SessionLocal


def run_item_pipeline_sync(db: Session, item: Item, image_bytes: bytes | None = None) -> None:
    """Run the full 4-agent pipeline synchronously inside an existing DB session."""
    ai_client = get_ai_client()
    intake = IntakeAgent(ai_client)
    matcher = MatcherAgent(ai_client)
    verifier = VerificationAgent(ai_client)
    coordinator = CoordinatorAgent()

    if image_bytes is None and item.image_filename:
        img_path = Path(UPLOAD_DIR) / item.image_filename
        if img_path.is_file():
            image_bytes = img_path.read_bytes()

    intake.run(db, item, image_bytes=image_bytes)
    matches = matcher.run(db, item)

    for match in matches:
        if match.score_total >= MATCH_THRESHOLD:
            verifier.run(db, match, answers=None)
            coordinator.run(db, "match_found", match)

    db.commit()


def run_item_pipeline_background(item_id: str) -> None:
    """BackgroundTask entrypoint that creates its own DB session and runs the pipeline."""
    db = SessionLocal()
    try:
        item = db.query(Item).filter(Item.id == item_id).first()
        if item is not None:
            run_item_pipeline_sync(db, item)
    finally:
        db.close()
