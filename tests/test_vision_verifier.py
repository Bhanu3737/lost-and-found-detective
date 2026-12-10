"""Tests for VisionVerifierAgent ('Detective'), detective question merging, fallback, and privacy."""

from __future__ import annotations

import json
from datetime import datetime, timedelta

from backend.agents import VisionVerifierAgent
from backend.ai.mock_client import MockAIClient
from backend.db import ActivityLog, Match
from tests.conftest import make_test_image_bytes


def _seed_pair_for_vision(client, with_photos: bool = True) -> tuple[str, str]:
    now = datetime.utcnow().replace(microsecond=0)
    secret_serial = "SN-9921-DETECTIVE"
    lost_files = (
        {"photo": ("lost.jpg", make_test_image_bytes((22, 24, 28)), "image/jpeg")}
        if with_photos
        else None
    )
    found_files = (
        {"photo": ("found.jpg", make_test_image_bytes((24, 26, 30)), "image/jpeg")}
        if with_photos
        else None
    )

    r1 = client.post(
        "/api/items",
        data={
            "item_type": "lost",
            "description": "Black Dell XPS laptop with mountain sticker and serial SN-9921-DETECTIVE.",
            "event_time": (now - timedelta(hours=5)).isoformat(),
            "location": "Library",
            "contact_name": "Vision Owner",
            "contact_email": "v.owner@campus.edu",
        },
        files=lost_files,
    )
    assert r1.status_code == 201

    r2 = client.post(
        "/api/items",
        data={
            "item_type": "found",
            "description": f"Black Dell XPS laptop with mountain sticker and serial {secret_serial}.",
            "event_time": (now - timedelta(hours=3)).isoformat(),
            "location": "Library",
            "held_at": "Library desk",
            "contact_name": "Vision Finder",
            "contact_email": "v.finder@campus.edu",
        },
        files=found_files,
    )
    assert r2.status_code == 201
    matches = client.get("/api/matches").json()
    assert matches
    return matches[0]["id"], secret_serial


def test_vision_check_endpoint_report_shape_and_privacy_before_verification(client, db_session):
    match_id, secret_serial = _seed_pair_for_vision(client, with_photos=True)

    # Run AI Vision Check before verification
    resp = client.post(f"/api/matches/{match_id}/vision-check")
    assert resp.status_code == 200
    report = resp.json()

    assert report["verdict"] in ("same", "likely_same", "different")
    assert 0.0 <= report["confidence"] <= 100.0
    assert report["mode"] == "mock"
    # Privacy: before verification, matching/differing features & detailed reasoning must be redacted
    assert report["matching_features"] == []
    assert report["differing_features"] == []
    assert "unlock after ownership verification" in report["reasoning"].lower()
    assert secret_serial not in resp.text

    # Serialized match also reflects redacted detective_report before verification
    m_resp = client.get(f"/api/matches/{match_id}")
    assert m_resp.status_code == 200
    m_data = m_resp.json()
    assert m_data["detective_report"] is not None
    assert m_data["detective_report"]["verdict"] == report["verdict"]
    assert m_data["detective_report"]["matching_features"] == []
    assert m_data["detective_report"]["differing_features"] == []

    # Check Activity Log and Timeline recorded VisionVerifierAgent
    logs = db_session.query(ActivityLog).filter(ActivityLog.agent_name == "VisionVerifierAgent").all()
    assert len(logs) >= 1
    timeline = client.get(f"/api/matches/{match_id}/timeline").json()
    assert any(ev["event_type"] == "vision_check" and ev["actor"] == "VisionVerifierAgent" for ev in timeline)


def test_detective_questions_merged_without_duplicates_and_no_answer_leak(client, db_session):
    match_id, secret_serial = _seed_pair_for_vision(client, with_photos=True)

    # Run vision-check twice to verify no duplicate questions & max 5 total
    assert client.post(f"/api/matches/{match_id}/vision-check").status_code == 200
    assert client.post(f"/api/matches/{match_id}/vision-check").status_code == 200

    match_row = db_session.query(Match).filter(Match.id == match_id).first()
    questions = json.loads(match_row.questions_json)
    assert len(questions) <= 5
    prompts = [q["prompt"].strip().lower() for q in questions]
    assert len(prompts) == len(set(prompts))
    assert any(q.get("source") == "detective" for q in questions)

    # Public /questions endpoint must never leak answers or raw serial
    q_resp = client.get(f"/api/matches/{match_id}/questions")
    assert q_resp.status_code == 200
    assert secret_serial not in q_resp.text
    for q in q_resp.json()["questions"]:
        assert "correct_answer" not in q
        assert "is_trap" not in q


def test_missing_photo_fallback_and_unlocked_after_verification(client, db_session):
    match_id, _ = _seed_pair_for_vision(client, with_photos=False)

    # Missing photos must fall back cleanly to attribute comparison without crashing
    resp = client.post(f"/api/matches/{match_id}/vision-check")
    assert resp.status_code == 200
    assert resp.json()["verdict"] in ("same", "likely_same", "different")

    # Complete verification to unlock full detective features
    questions = client.get(f"/api/matches/{match_id}/questions").json()["questions"]
    answers = []
    for q in questions:
        if q["question_type"] == "mcq" and q["options"] and "None of these / not applicable" in q["options"]:
            answers.append({"question_id": q["id"], "answer": "None of these / not applicable"})
        elif q["question_type"] == "mcq" and "Dell" in (q["options"] or []):
            answers.append({"question_id": q["id"], "answer": "Dell"})
        elif q["question_type"] == "mcq" and "Black" in (q["options"] or []):
            answers.append({"question_id": q["id"], "answer": "Black"})
        else:
            answers.append({"question_id": q["id"], "answer": "SN-9921-DETECTIVE mountain sticker"})

    v_res = client.post(f"/api/matches/{match_id}/verify", json={"answers": answers})
    assert v_res.status_code == 200
    assert v_res.json()["passed"] is True

    # After verification, detective_report unlocks matching_features & reasoning
    unlocked_match = client.get(f"/api/matches/{match_id}").json()
    det = unlocked_match["detective_report"]
    assert det is not None
    assert len(det["matching_features"]) >= 1
    assert "unlock after ownership verification" not in det["reasoning"].lower()

    # Direct VisionVerifierAgent.run works on verified match as well
    match_row = db_session.query(Match).filter(Match.id == match_id).first()
    direct_report = VisionVerifierAgent(MockAIClient()).run(db_session, match_row)
    assert len(direct_report.matching_features) >= 1
