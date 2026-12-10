"""Pytest configuration with isolated temporary SQLite database and upload directory."""

from __future__ import annotations

import io
import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

# Ensure no Gemini network calls during tests
os.environ["GEMINI_API_KEY"] = ""
os.environ["DEMO_MODE"] = "1"

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import backend.config as cfg
import backend.db as db_mod
import backend.agents.matcher as matcher_mod
import backend.routers.system as system_mod
import backend.security as sec_mod
import backend.services.pipeline as pipeline_mod
from backend.main import app


@pytest.fixture(autouse=True)
def isolated_env(tmp_path, monkeypatch):
    """Give every test a fresh SQLite DB, upload dir, and cleared rate limiter."""
    test_db_path = tmp_path / "test_lnf.db"
    test_uploads = tmp_path / "uploads"
    test_uploads.mkdir(parents=True, exist_ok=True)

    test_engine = create_engine(
        f"sqlite:///{test_db_path.as_posix()}",
        connect_args={"check_same_thread": False},
        future=True,
    )
    TestSession = sessionmaker(autocommit=False, autoflush=False, bind=test_engine, future=True)

    monkeypatch.setattr(db_mod, "engine", test_engine)
    monkeypatch.setattr(db_mod, "SessionLocal", TestSession)
    monkeypatch.setattr(system_mod, "engine", test_engine)
    monkeypatch.setattr(pipeline_mod, "SessionLocal", TestSession)

    monkeypatch.setattr(cfg, "UPLOAD_DIR", test_uploads)
    monkeypatch.setattr(sec_mod, "UPLOAD_DIR", test_uploads)
    monkeypatch.setattr(matcher_mod, "UPLOAD_DIR", test_uploads)
    monkeypatch.setattr(pipeline_mod, "UPLOAD_DIR", test_uploads)
    monkeypatch.setattr(system_mod, "UPLOAD_DIR", test_uploads)

    # Patch default arg in process_and_save_upload via wrapper if needed
    orig_save = sec_mod.process_and_save_upload

    def _patched_save(raw_bytes: bytes, upload_dir: Path = test_uploads):
        return orig_save(raw_bytes, upload_dir=test_uploads)

    import backend.routers.items as items_router
    monkeypatch.setattr(items_router, "process_and_save_upload", _patched_save)

    db_mod.Base.metadata.create_all(bind=test_engine)
    sec_mod.rate_limiter.reset()
    yield
    test_engine.dispose()


@pytest.fixture()
def client():
    """Return a FastAPI TestClient wired to the isolated DB."""
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def db_session():
    """Yield an isolated SQLAlchemy session."""
    db = db_mod.SessionLocal()
    try:
        yield db
    finally:
        db.close()


def make_test_image_bytes(color: tuple[int, int, int] = (20, 40, 180), fmt: str = "JPEG") -> bytes:
    """Create a small valid in-memory image for upload tests."""
    img = Image.new("RGB", (320, 240), color=color)
    buf = io.BytesIO()
    img.save(buf, format=fmt)
    return buf.getvalue()
