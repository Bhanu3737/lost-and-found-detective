"""Tests enforcing strict server-side privacy redaction for FOUND items and user emails."""

from __future__ import annotations

from datetime import datetime, timedelta

from tests.conftest import make_test_image_bytes


def test_found_item_redacted_across_all_endpoints_before_verification(client):
    now = datetime.utcnow().replace(microsecond=0)
    lost_time = (now - timedelta(hours=5)).isoformat()
    found_time = (now - timedelta(hours=3)).isoformat()

    # Submit lost item
    r_lost = client.post(
        "/api/items",
        data={
            "item_type": "lost",
            "description": "Black Dell laptop with a rocket sticker and serial Z9988.",
            "event_time": lost_time,
            "location": "Library",
            "contact_name": "Owner Alice",
            "contact_email": "owner.alice@campus.edu",
        },
        files={"photo": ("lost.jpg", make_test_image_bytes((20, 20, 25)), "image/jpeg")},
    )
    assert r_lost.status_code == 201

    # Submit found item with sensitive secrets
    secret_serial = "SECRET-SN-7741"
    secret_finder_name = "FinderBobSecret"
    secret_finder_email = "finder.bob@campus.edu"
    r_found = client.post(
        "/api/items",
        data={
            "item_type": "found",
            "description": f"Black Dell laptop with a rocket sticker and serial {secret_serial} inside blue sleeve.",
            "event_time": found_time,
            "location": "Library",
            "held_at": "Library desk",
            "contact_name": secret_finder_name,
            "contact_email": secret_finder_email,
        },
        files={"photo": ("found.jpg", make_test_image_bytes((22, 22, 26)), "image/jpeg")},
    )
    assert r_found.status_code == 201
    found_id = r_found.json()["id"]

    # Check creation response, list, detail, matches, preview-matches, search, notifications
    endpoints_to_check = [
        r_found.text,
        client.get("/api/items").text,
        client.get(f"/api/items/{found_id}").text,
        client.get("/api/matches").text,
        client.get("/api/notifications").text,
        client.get("/api/activity-log").text,
    ]
    for body_text in endpoints_to_check:
        assert secret_serial not in body_text
        assert secret_finder_name not in body_text
        assert secret_finder_email not in body_text
        assert "owner.alice@campus.edu" not in body_text

    # Check found item public fields on GET /api/items/{found_id}
    found_pub = client.get(f"/api/items/{found_id}").json()
    assert found_pub["item_type"] == "found"
    assert found_pub["location_zone"] == "Academic Core"
    assert "location" not in found_pub
    assert "description" not in found_pub
    assert "brand" not in found_pub
    assert "private_details" not in found_pub
    assert "image_url" not in found_pub
    assert found_pub["blurred_thumbnail_url"].startswith("/uploads/blur_")

    # Check preview-matches does NOT expose private fields and writes NO new items
    before_count = len(client.get("/api/items").json())
    prev = client.post(
        "/api/items/preview-matches",
        json={
            "description": "Black Dell laptop with rocket sticker",
            "location": "Library",
            "datetime": lost_time,
        },
    )
    assert prev.status_code == 200
    assert secret_serial not in prev.text
    assert secret_finder_email not in prev.text
    after_count = len(client.get("/api/items").json())
    assert after_count == before_count

    # Check verification questions do not reveal answers or raw private serial
    matches = client.get("/api/matches").json()
    assert len(matches) >= 1
    match_id = matches[0]["id"]
    q_resp = client.get(f"/api/matches/{match_id}/questions")
    assert q_resp.status_code == 200
    assert secret_serial not in q_resp.text
    for q in q_resp.json()["questions"]:
        assert "correct_answer" not in q
        assert "is_trap" not in q
