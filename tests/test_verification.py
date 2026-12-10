"""Tests for verification grading, 3-attempt lockout, and trap-question high-risk lock."""

from __future__ import annotations

from datetime import datetime, timedelta


def _create_matched_pair(client) -> str:
    now = datetime.utcnow().replace(microsecond=0)
    client.post(
        "/api/items",
        data={
            "item_type": "lost",
            "description": "Black Dell laptop with mountain sticker and serial SN-5511.",
            "event_time": (now - timedelta(hours=5)).isoformat(),
            "location": "Library",
            "contact_name": "Claimant",
            "contact_email": "claimant@campus.edu",
        },
    )
    client.post(
        "/api/items",
        data={
            "item_type": "found",
            "description": "Black Dell laptop with mountain sticker and serial SN-5511.",
            "event_time": (now - timedelta(hours=3)).isoformat(),
            "location": "Library",
            "held_at": "Library desk",
            "contact_name": "Finder",
            "contact_email": "finder@campus.edu",
        },
    )
    matches = client.get("/api/matches").json()
    assert matches
    return matches[0]["id"]


def test_three_wrong_attempts_lock_match(client):
    match_id = _create_matched_pair(client)
    q_data = client.get(f"/api/matches/{match_id}/questions").json()
    questions = q_data["questions"]

    # Wrong answers on real questions, safe answer on last (trap) question to isolate 3-attempt lockout
    wrong_answers = []
    for q in questions:
        if q["question_type"] == "mcq" and q["options"] and "None of these / not applicable" in q["options"]:
            wrong_answers.append({"question_id": q["id"], "answer": "None of these / not applicable"})
        elif q["question_type"] == "mcq":
            wrong_opt = next(o for o in q["options"] if o.lower() != "dell")
            wrong_answers.append({"question_id": q["id"], "answer": wrong_opt})
        else:
            wrong_answers.append({"question_id": q["id"], "answer": "completely wrong guess xyz"})

    for attempt in (1, 2):
        r = client.post(f"/api/matches/{match_id}/verify", json={"answers": wrong_answers})
        assert r.status_code == 200
        body = r.json()
        assert body["passed"] is False
        assert body["status"] == "Matched"
        assert body["attempts_remaining"] == 3 - attempt

    r3 = client.post(f"/api/matches/{match_id}/verify", json={"answers": wrong_answers})
    assert r3.status_code == 200
    b3 = r3.json()
    assert b3["passed"] is False
    assert b3["status"] == "Locked"
    assert b3["manual_review_required"] is True

    # 4th attempt is rejected with 409 Conflict
    r4 = client.post(f"/api/matches/{match_id}/verify", json={"answers": wrong_answers})
    assert r4.status_code == 409


def test_trap_question_failure_triggers_immediate_lock(client):
    match_id = _create_matched_pair(client)
    q_data = client.get(f"/api/matches/{match_id}/questions").json()
    questions = q_data["questions"]

    # Answer wrong AND fall for the trap question on attempt #1 -> immediate Locked
    bad_trap_answers = []
    for q in questions:
        if q["question_type"] == "mcq" and q["options"] and "None of these / not applicable" in q["options"]:
            bad_trap_answers.append({"question_id": q["id"], "answer": q["options"][0]})
        elif q["question_type"] == "mcq":
            wrong_opt = next(o for o in q["options"] if o.lower() != "dell")
            bad_trap_answers.append({"question_id": q["id"], "answer": wrong_opt})
        else:
            bad_trap_answers.append({"question_id": q["id"], "answer": "wrong text"})

    r = client.post(f"/api/matches/{match_id}/verify", json={"answers": bad_trap_answers})
    assert r.status_code == 200
    body = r.json()
    assert body["passed"] is False
    assert body["status"] == "Locked"
    assert body["manual_review_required"] is True
    # Claimant response must NOT reveal red_flags
    assert "red_flags" not in body

    # Security view shows risk_level == high and red flags
    sec = client.get("/api/security/reviews").json()
    assert any(row["match_id"] == match_id and row["risk_level"] == "high" for row in sec)
