"""SQLAlchemy database engine, session management, and ORM models."""

from __future__ import annotations

from datetime import datetime, timezone
from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    create_engine,
)
from sqlalchemy.orm import DeclarativeBase, Session, relationship, sessionmaker

from backend.config import DATABASE_URL


def utc_now() -> datetime:
    """Return current UTC time as a naive datetime for consistent SQLite storage."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}
engine = create_engine(DATABASE_URL, connect_args=connect_args, future=True)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine, future=True)


class Base(DeclarativeBase):
    """Declarative base for all ORM models."""


class Item(Base):
    """Lost or Found item report with AI-extracted attributes."""

    __tablename__ = "items"

    id = Column(String(32), primary_key=True, index=True)
    item_type = Column(String(16), nullable=False, index=True)  # "lost" | "found"
    description = Column(Text, nullable=False)
    event_time = Column(DateTime, nullable=False, index=True)
    location = Column(String(64), nullable=False, index=True)
    location_zone = Column(String(64), nullable=False)
    contact_name = Column(String(120), nullable=False)
    contact_email = Column(String(254), nullable=False, index=True)
    held_at = Column(String(64), nullable=True)

    image_filename = Column(String(128), nullable=True)
    blurred_filename = Column(String(128), nullable=True)
    image_phash = Column(String(32), nullable=True)
    image_histogram = Column(Text, nullable=True)
    dominant_color = Column(String(32), nullable=True)

    category = Column(String(64), nullable=False, default="Other", index=True)
    color = Column(String(32), nullable=False, default="unknown")
    brand = Column(String(64), nullable=False, default="unknown")
    condition = Column(String(32), nullable=False, default="unknown")
    distinguishing_features = Column(Text, nullable=False, default="[]")
    private_details = Column(Text, nullable=False, default="[]")
    normalized_summary = Column(Text, nullable=False, default="")
    extraction_confidence = Column(Float, nullable=False, default=0.0)
    embedding_json = Column(Text, nullable=True)

    status = Column(String(32), nullable=False, default="Reported", index=True)
    flagged_suspicious = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, nullable=False, default=utc_now, index=True)


class Match(Base):
    """Candidate match between a lost item and a found item."""

    __tablename__ = "matches"

    id = Column(String(32), primary_key=True, index=True)
    lost_item_id = Column(String(32), ForeignKey("items.id", ondelete="CASCADE"), nullable=False, index=True)
    found_item_id = Column(String(32), ForeignKey("items.id", ondelete="CASCADE"), nullable=False, index=True)

    score_text = Column(Float, nullable=False, default=0.0)
    score_image = Column(Float, nullable=False, default=0.0)
    score_time = Column(Float, nullable=False, default=0.0)
    score_location = Column(Float, nullable=False, default=0.0)
    score_total = Column(Float, nullable=False, default=0.0, index=True)
    explanation = Column(Text, nullable=False, default="")
    image_compare_json = Column(Text, nullable=True)

    status = Column(String(32), nullable=False, default="Matched", index=True)
    questions_json = Column(Text, nullable=True)
    attempts_used = Column(Integer, nullable=False, default=0)
    locked_until = Column(DateTime, nullable=True)
    manual_review_required = Column(Boolean, nullable=False, default=False)
    risk_level = Column(String(16), nullable=False, default="low")
    red_flags_json = Column(Text, nullable=False, default="[]")
    last_grade_json = Column(Text, nullable=True)

    handover_place = Column(String(64), nullable=True)
    handover_time = Column(DateTime, nullable=True)
    handover_code = Column(String(12), nullable=True)
    verified_at = Column(DateTime, nullable=True)
    recovered_at = Column(DateTime, nullable=True)

    created_at = Column(DateTime, nullable=False, default=utc_now, index=True)
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)

    lost_item = relationship("Item", foreign_keys=[lost_item_id], lazy="joined")
    found_item = relationship("Item", foreign_keys=[found_item_id], lazy="joined")


class MatchEvent(Base):
    """Chronological timeline event for a match."""

    __tablename__ = "match_events"

    id = Column(Integer, primary_key=True, autoincrement=True)
    match_id = Column(String(32), ForeignKey("matches.id", ondelete="CASCADE"), nullable=False, index=True)
    event_type = Column(String(48), nullable=False)
    description = Column(Text, nullable=False)
    actor = Column(String(64), nullable=False)
    timestamp = Column(DateTime, nullable=False, default=utc_now, index=True)


class ActivityLog(Base):
    """Agent execution audit log."""

    __tablename__ = "activity_logs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    timestamp = Column(DateTime, nullable=False, default=utc_now, index=True)
    agent_name = Column(String(64), nullable=False, index=True)
    action = Column(String(128), nullable=False)
    reasoning = Column(Text, nullable=False)
    item_id = Column(String(32), nullable=True, index=True)
    match_id = Column(String(32), nullable=True, index=True)
    ai_mode = Column(String(16), nullable=False, default="mock")


class OutboxNotification(Base):
    """In-app notifications and simulated platform emails."""

    __tablename__ = "outbox"

    id = Column(Integer, primary_key=True, autoincrement=True)
    created_at = Column(DateTime, nullable=False, default=utc_now, index=True)
    recipient_role = Column(String(32), nullable=False)  # owner | finder | security
    recipient_email = Column(String(254), nullable=False)
    subject = Column(String(200), nullable=False)
    body = Column(Text, nullable=False)
    item_id = Column(String(32), nullable=True)
    match_id = Column(String(32), nullable=True)
    channel = Column(String(32), nullable=False, default="email_simulated")


def init_db() -> None:
    """Create all database tables if they do not exist."""
    Base.metadata.create_all(bind=engine)


def get_db() -> Session:
    """FastAPI dependency yielding a SQLAlchemy session."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
