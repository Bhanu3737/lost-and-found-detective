"""Seed script creating realistic active pairs, edge-case pairs, and historical recovered items."""

from __future__ import annotations

import io
import json
import sys
from datetime import timedelta
from pathlib import Path

from PIL import Image, ImageDraw

# Allow running directly as `python scripts/seed.py`
ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from backend.agents import IntakeAgent, VisionVerifierAgent
from backend.ai import get_ai_client
from backend.config import LOCATION_ZONES, MATCH_THRESHOLD, STATUS_RECOVERED, STATUS_REPORTED, UPLOAD_DIR
from backend.db import ActivityLog, Base, Item, Match, engine, SessionLocal, utc_now
from backend.security import generate_id, process_and_save_upload
from backend.services.pipeline import run_item_pipeline_sync


def _make_placeholder_image(bg_rgb: tuple[int, int, int], accent_rgb: tuple[int, int, int], shape: str) -> bytes:
    """Generate a compact (<15 KB) Pillow JPEG placeholder image."""
    img = Image.new("RGB", (480, 360), color=(240, 244, 248))
    draw = ImageDraw.Draw(img)
    if shape == "laptop":
        draw.rectangle([90, 80, 390, 270], fill=bg_rgb, outline=(30, 30, 30), width=4)
        draw.rectangle([110, 100, 370, 245], fill=(45, 55, 72))
        draw.ellipse([320, 210, 355, 240], fill=accent_rgb)
    elif shape == "bottle":
        draw.rounded_rectangle([190, 90, 290, 310], radius=24, fill=bg_rgb, outline=(30, 30, 30), width=3)
        draw.rectangle([210, 55, 270, 95], fill=accent_rgb)
    elif shape == "keys":
        draw.ellipse([130, 120, 210, 200], outline=bg_rgb, width=8)
        draw.rectangle([205, 152, 330, 170], fill=bg_rgb)
        draw.rectangle([290, 170, 305, 195], fill=bg_rgb)
        draw.rounded_rectangle([90, 185, 165, 245], radius=10, fill=accent_rgb)
    else:
        draw.rounded_rectangle([130, 100, 350, 260], radius=18, fill=bg_rgb, outline=accent_rgb, width=5)

    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=82)
    return buf.getvalue()


def _create_item_record(
    db,
    *,
    item_type: str,
    description: str,
    event_time,
    location: str,
    contact_name: str,
    contact_email: str,
    held_at: str | None = None,
    img_bytes: bytes | None = None,
    status: str = STATUS_REPORTED,
) -> tuple[Item, bytes | None]:
    upload_meta = process_and_save_upload(img_bytes) if img_bytes else {}
    item = Item(
        id=generate_id("itm"),
        item_type=item_type,
        description=description,
        event_time=event_time,
        location=location,
        location_zone=LOCATION_ZONES.get(location, "Campus"),
        contact_name=contact_name,
        contact_email=contact_email,
        held_at=held_at,
        image_filename=upload_meta.get("filename"),
        blurred_filename=upload_meta.get("blurred_filename"),
        image_phash=upload_meta.get("phash"),
        image_histogram=upload_meta.get("histogram_json"),
        dominant_color=upload_meta.get("dominant_color"),
        normalized_summary=description[:150],
        status=status,
        created_at=utc_now(),
    )
    db.add(item)
    db.flush()
    return item, upload_meta.get("sanitized_bytes")


def seed_database(reset: bool = True) -> dict[str, int]:
    """Populate the database with realistic active + historical lost & found data."""
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    if reset:
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        for f in UPLOAD_DIR.iterdir():
            if f.is_file() and f.name != ".gitkeep":
                try:
                    f.unlink()
                except OSError:
                    pass
    else:
        Base.metadata.create_all(bind=engine)

    now = utc_now().replace(minute=0, second=0, microsecond=0)
    db = SessionLocal()
    try:
        # 3 strong pairs + 1 near-miss pair + 1 time-fail pair + unmatched items
        active_specs = [
            # Pair 1: Strong match — Black Dell laptop (Library -> CS Building, 2h later)
            {
                "item_type": "lost",
                "description": "Black Dell XPS 13 laptop with a mountain sunset sticker near the trackpad and serial SN-8842.",
                "event_time": now - timedelta(hours=18),
                "location": "Library",
                "contact_name": "Aarav Patel",
                "contact_email": "aarav.patel@campus.edu",
                "img": _make_placeholder_image((28, 30, 34), (245, 158, 11), "laptop"),
            },
            {
                "item_type": "found",
                "description": "Black Dell XPS 13 laptop with a mountain sunset sticker near the trackpad, serial SN-8842, inside a dark grey sleeve.",
                "event_time": now - timedelta(hours=16),
                "location": "CS Building",
                "held_at": "Library desk",
                "contact_name": "Meera Nair",
                "contact_email": "meera.nair@campus.edu",
                "img": _make_placeholder_image((30, 32, 36), (245, 158, 11), "laptop"),
            },
            # Pair 2: Strong match — Blue Hydroflask bottle (Sports Complex -> Main Canteen, 3h later)
            {
                "item_type": "lost",
                "description": "Blue Hydroflask water bottle 32oz with a campus robotics club sticker and small dent on bottom.",
                "event_time": now - timedelta(hours=14),
                "location": "Sports Complex",
                "contact_name": "Riya Sharma",
                "contact_email": "riya.sharma@campus.edu",
                "img": _make_placeholder_image((37, 99, 235), (255, 255, 255), "bottle"),
            },
            {
                "item_type": "found",
                "description": "Blue Hydroflask water bottle 32oz with robotics club sticker and a dent near the base.",
                "event_time": now - timedelta(hours=11),
                "location": "Main Canteen",
                "held_at": "Security office",
                "contact_name": "Kabir Verma",
                "contact_email": "kabir.verma@campus.edu",
                "img": _make_placeholder_image((42, 102, 230), (245, 245, 245), "bottle"),
            },
            # Pair 3: Strong match — Silver keys with red tag (Hostel A -> Hostel A, 1h later)
            {
                "item_type": "lost",
                "description": "Silver house keys on a brass ring with a red fabric tag labeled Room 204.",
                "event_time": now - timedelta(hours=9),
                "location": "Hostel A",
                "contact_name": "Devika Rao",
                "contact_email": "devika.rao@campus.edu",
                "img": _make_placeholder_image((185, 190, 198), (220, 38, 38), "keys"),
            },
            {
                "item_type": "found",
                "description": "Silver keys with a red tag reading Room 204 and two small locker keys.",
                "event_time": now - timedelta(hours=8),
                "location": "Hostel A",
                "held_at": "Security office",
                "contact_name": "Siddharth Roy",
                "contact_email": "siddharth.roy@campus.edu",
                "img": _make_placeholder_image((190, 195, 200), (215, 42, 42), "keys"),
            },
            # Pair 4: Near-miss (same category Drinkware, different color/brand)
            {
                "item_type": "lost",
                "description": "Green Stanley thermos mug with black handle left near lecture bench.",
                "event_time": now - timedelta(hours=40),
                "location": "Auditorium",
                "contact_name": "Nikhil Joshi",
                "contact_email": "nikhil.joshi@campus.edu",
                "img": _make_placeholder_image((34, 139, 87), (25, 25, 25), "bottle"),
            },
            {
                "item_type": "found",
                "description": "Red Yeti tumbler cup with clear lid found beside exit stairs.",
                "event_time": now - timedelta(hours=10),
                "location": "Parking Lot",
                "held_at": "Library desk",
                "contact_name": "Tanya Sen",
                "contact_email": "tanya.sen@campus.edu",
                "img": _make_placeholder_image((200, 45, 45), (220, 220, 220), "bottle"),
            },
            # Pair 5: Time-fail pair (found BEFORE lost time, non-adjacent location)
            {
                "item_type": "lost",
                "description": "Brown leather wallet containing student transit pass and gym card.",
                "event_time": now - timedelta(hours=5),
                "location": "Hostel B",
                "contact_name": "Ananya Iyer",
                "contact_email": "ananya.iyer@campus.edu",
                "img": _make_placeholder_image((120, 72, 40), (60, 35, 20), "other"),
            },
            {
                "item_type": "found",
                "description": "Tan bifold cardholder pouch containing a transit pass and receipt.",
                "event_time": now - timedelta(hours=30),  # Found BEFORE lost!
                "location": "Admin Block",
                "held_at": "Security office",
                "contact_name": "Rohan Das",
                "contact_email": "rohan.das@campus.edu",
                "img": _make_placeholder_image((185, 145, 100), (95, 70, 45), "other"),
            },
            # Unmatched items
            {
                "item_type": "lost",
                "description": "Black Sony noise-cancelling headphones in a hard zip case.",
                "event_time": now - timedelta(hours=12),
                "location": "Bus Stop",
                "contact_name": "Vikram Malhotra",
                "contact_email": "vikram.m@campus.edu",
                "img": _make_placeholder_image((30, 30, 35), (100, 116, 139), "other"),
            },
            {
                "item_type": "found",
                "description": "Yellow umbrella with wooden curved handle found beside bike rack.",
                "event_time": now - timedelta(hours=7),
                "location": "Parking Lot",
                "held_at": "Finder keeps it",
                "contact_name": "Pooja Kapoor",
                "contact_email": "pooja.k@campus.edu",
                "img": _make_placeholder_image((234, 179, 8), (120, 72, 40), "other"),
            },
        ]

        for spec in active_specs:
            item, sanitized_bytes = _create_item_record(
                db,
                item_type=spec["item_type"],
                description=spec["description"],
                event_time=spec["event_time"],
                location=spec["location"],
                contact_name=spec["contact_name"],
                contact_email=spec["contact_email"],
                held_at=spec.get("held_at"),
                img_bytes=spec["img"],
            )
            run_item_pipeline_sync(db, item, image_bytes=sanitized_bytes)

        # Historical Recovered items (varied campus locations & peak afternoon hours for Insights)
        ai_client = get_ai_client()
        intake = IntakeAgent(ai_client)
        historical_specs = [
            ("lost", "Silver Apple MacBook charger 67W with braided cable.", "Library", 16, 4),
            ("lost", "Black Lenovo ThinkPad laptop sleeve with mouse inside.", "Library", 17, 5),
            ("lost", "Black Logitech wireless mouse left near study pod.", "Library", 16, 6),
            ("lost", "Blue Nike backpack with math textbook inside.", "CS Building", 15, 4),
            ("lost", "Silver Casio wristwatch with metal strap.", "Main Canteen", 13, 3),
            ("lost", "Black JanSport wallet with campus ID card.", "Bus Stop", 18, 5),
            ("lost", "White Apple AirPods charging case.", "Auditorium", 17, 6),
            ("found", "Silver Apple MacBook charger returned to owner.", "Library", 17, 4),
        ]
        for idx, (itype, desc, loc, hour_of_day, days_ago) in enumerate(historical_specs):
            ev_time = (now - timedelta(days=days_ago)).replace(hour=hour_of_day, minute=15)
            item, _ = _create_item_record(
                db,
                item_type=itype,
                description=desc,
                event_time=ev_time,
                location=loc,
                contact_name=f"Historical User {idx + 1}",
                contact_email=f"history{idx + 1}@campus.edu",
                held_at="Library desk" if itype == "found" else None,
                status=STATUS_RECOVERED,
            )
            intake.run(db, item)
        db.commit()

        # Pre-run VisionVerifierAgent on the top seeded match so a Detective Report is visible immediately
        # while keeping all seeded matches ready for the "Run AI Vision Check" button.
        top_match = (
            db.query(Match)
            .filter(Match.score_total >= MATCH_THRESHOLD)
            .order_by(Match.score_total.desc())
            .first()
        )
        if top_match is not None:
            VisionVerifierAgent(ai_client).run(db, top_match)
            db.commit()

        return {
            "items": db.query(Item).count(),
            "matches": db.query(Match).count(),
            "activity_logs": db.query(ActivityLog).count(),
        }
    finally:
        db.close()


if __name__ == "__main__":
    summary = seed_database(reset=True)
    print("Seed completed:", json.dumps(summary))
