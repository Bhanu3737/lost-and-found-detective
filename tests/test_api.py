"""End-to-end API, upload validation, NL search, duplicate detection, hotspots, and receipt tests."""

from __future__ import annotations

import io
from datetime import datetime, timedelta

from PIL import Image

from tests.conftest import make_test_image_bytes


def test_health_and_docs_and_upload_validation(client):
    h = client.get("/api/health")
    assert h.status_code == 200
    assert h.json()["mode"] == "mock"

    docs = client.get("/docs")
    assert docs.status_code == 200

    now = datetime.utcnow().replace(microsecond=0)
    # Invalid image bytes disguised as .jpg -> 400
    bad_img = client.post(
        "/api/items",
        data={
            "item_type": "lost",
            "description": "Lost laptop near library desk.",
            "event_time": (now - timedelta(hours=2)).isoformat(),
            "location": "Library",
            "contact_name": "Tester",
            "contact_email": "tester@campus.edu",
        },
        files={"photo": ("fake.jpg", b"not-actually-an-image", "image/jpeg")},
    )
    assert bad_img.status_code == 400

    # Oversized upload (>5 MB) -> 413
    too_big = client.post(
        "/api/items",
        data={
            "item_type": "lost",
            "description": "Lost laptop near library desk.",
            "event_time": (now - timedelta(hours=2)).isoformat(),
            "location": "Library",
            "contact_name": "Tester",
            "contact_email": "tester@campus.edu",
        },
        files={"photo": ("huge.jpg", b"A" * (5 * 1024 * 1024 + 10), "image/jpeg")},
    )
    assert too_big.status_code == 413


def test_exif_stripping_on_upload(client):
    import backend.config as cfg

    # Create JPEG with EXIF GPS/Make tag
    img = Image.new("RGB", (1600, 1200), color=(40, 80, 120))
    exif = Image.Exif()
    exif[0x010F] = "SecretCameraMake"
    buf = io.BytesIO()
    img.save(buf, format="JPEG", exif=exif)

    now = datetime.utcnow().replace(microsecond=0)
    res = client.post(
        "/api/items",
        data={
            "item_type": "lost",
            "description": "Blue Hydroflask bottle with stickers.",
            "event_time": (now - timedelta(hours=1)).isoformat(),
            "location": "Library",
            "contact_name": "Exif Tester",
            "contact_email": "exif@campus.edu",
        },
        files={"photo": ("exif.jpg", buf.getvalue(), "image/jpeg")},
    )
    assert res.status_code == 201
    filename = res.json()["image_url"].split("/uploads/")[-1]
    saved_path = cfg.UPLOAD_DIR / filename
    with Image.open(saved_path) as saved:
        assert max(saved.size) <= 1280
        assert len(saved.getexif()) == 0


def test_nl_search_parse_and_duplicate_detection(client):
    parsed = client.post(
        "/api/search/parse",
        json={"query": "blue bottle near library yesterday"},
    )
    assert parsed.status_code == 200
    p = parsed.json()
    assert p["color"] == "blue"
    assert p["category"] == "Drinkware"
    assert p["location"] == "Library"
    assert p["time_from"] is not None

    now = datetime.utcnow().replace(microsecond=0)
    payload = {
        "item_type": "lost",
        "description": "Black Dell XPS 13 laptop with mountain sticker near trackpad.",
        "event_time": (now - timedelta(hours=3)).isoformat(),
        "location": "CS Building",
        "contact_name": "Dup User",
        "contact_email": "dup@campus.edu",
    }
    first = client.post("/api/items", data=payload)
    assert first.status_code == 201

    dup = client.post("/api/items", data=payload)
    assert dup.status_code == 409
    assert dup.json()["duplicate_of"] == first.json()["id"]

    confirmed = client.post("/api/items", data={**payload, "confirm_duplicate": "true"})
    assert confirmed.status_code == 201


def test_end_to_end_match_verify_receipt_and_recovery(client):
    now = datetime.utcnow().replace(microsecond=0)
    r1 = client.post(
        "/api/items",
        data={
            "item_type": "lost",
            "description": "Black Dell laptop with mountain sticker and serial SN-8842.",
            "event_time": (now - timedelta(hours=6)).isoformat(),
            "location": "Library",
            "contact_name": "E2E Owner",
            "contact_email": "e2e.owner@campus.edu",
        },
        files={"photo": ("lost.jpg", make_test_image_bytes((25, 25, 30)), "image/jpeg")},
    )
    assert r1.status_code == 201

    r2 = client.post(
        "/api/items",
        data={
            "item_type": "found",
            "description": "Black Dell laptop with mountain sticker and serial SN-8842.",
            "event_time": (now - timedelta(hours=4)).isoformat(),
            "location": "Library",
            "held_at": "Library desk",
            "contact_name": "E2E Finder",
            "contact_email": "e2e.finder@campus.edu",
        },
        files={"photo": ("found.jpg", make_test_image_bytes((25, 25, 30)), "image/jpeg")},
    )
    assert r2.status_code == 201

    matches = client.get("/api/matches").json()
    assert len(matches) == 1
    match_id = matches[0]["id"]
    assert matches[0]["status"] == "Matched"

    # Receipt forbidden before verification -> 403
    rec_before = client.get(f"/api/matches/{match_id}/receipt")
    assert rec_before.status_code == 403

    # Answer verification questions accurately
    questions = client.get(f"/api/matches/{match_id}/questions").json()["questions"]
    answers = []
    for q in questions:
        if q["question_type"] == "mcq" and q["options"] and "None of these / not applicable" in q["options"]:
            answers.append({"question_id": q["id"], "answer": "None of these / not applicable"})
        elif q["question_type"] == "mcq":
            answers.append({"question_id": q["id"], "answer": "Dell"})
        else:
            answers.append({"question_id": q["id"], "answer": "SN-8842 mountain sticker"})

    v_res = client.post(f"/api/matches/{match_id}/verify", json={"answers": answers})
    assert v_res.status_code == 200
    v_body = v_res.json()
    assert v_body["passed"] is True
    assert v_body["status"] == "Handover Scheduled"

    handover_code = v_body["match"]["handover"]["handover_code"]
    assert len(handover_code) == 6
    # Found item details now unlocked
    assert "SN-8842" in v_body["match"]["found_item"]["description"]

    # Receipt now returns 200 HTML containing the code and photo ID notice
    rec_after = client.get(f"/api/matches/{match_id}/receipt")
    assert rec_after.status_code == 200
    assert handover_code in rec_after.text
    assert "Present a photo ID at handover" in rec_after.text

    # Confirm recovery with wrong code fails, valid code succeeds
    bad_rec = client.post(f"/api/matches/{match_id}/confirm-recovery", json={"handover_code": "000000"})
    assert bad_rec.status_code == 400

    good_rec = client.post(f"/api/matches/{match_id}/confirm-recovery", json={"handover_code": handover_code})
    assert good_rec.status_code == 200
    assert good_rec.json()["status"] == "Recovered"

    # Hotspots endpoint returns all 10 locations and insight
    hotspots = client.get("/api/stats/hotspots")
    assert hotspots.status_code == 200
    hs = hotspots.json()
    assert len(hs["locations"]) == 10
    assert hs["ai_insight"]
