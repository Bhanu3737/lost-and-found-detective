"""Tests for status machine transitions and match timeline ordering."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from backend.config import (
    STATUS_HANDOVER_SCHEDULED,
    STATUS_MATCHED,
    STATUS_RECOVERED,
    STATUS_REJECTED,
    STATUS_VERIFIED,
)
from backend.db import Item, Match, utc_now
from backend.services.status_machine import (
    InvalidStatusTransitionError,
    transition_match_status,
)


def test_valid_and_invalid_status_transitions(db_session):
    lost = Item(
        id="itm_st_l",
        item_type="lost",
        description="Lost silver keys",
        event_time=utc_now() - timedelta(hours=3),
        location="Hostel A",
        location_zone="Residential Zone",
        contact_name="Owner",
        contact_email="o@campus.edu",
    )
    found = Item(
        id="itm_st_f",
        item_type="found",
        description="Found silver keys",
        event_time=utc_now() - timedelta(hours=2),
        location="Hostel A",
        location_zone="Residential Zone",
        contact_name="Finder",
        contact_email="f@campus.edu",
        held_at="Security office",
    )
    db_session.add_all([lost, found])
    match = Match(
        id="mat_st_1",
        lost_item_id=lost.id,
        found_item_id=found.id,
        status=STATUS_MATCHED,
        score_total=85.0,
    )
    db_session.add(match)
    db_session.flush()

    # Cannot jump directly from Matched -> Recovered
    with pytest.raises(InvalidStatusTransitionError):
        transition_match_status(db_session, match, STATUS_RECOVERED, "System", "Illegal skip")

    # Valid path: Matched -> Verified -> Handover Scheduled -> Recovered
    transition_match_status(db_session, match, STATUS_VERIFIED, "VerificationAgent", "Verified")
    transition_match_status(db_session, match, STATUS_HANDOVER_SCHEDULED, "CoordinatorAgent", "Scheduled")
    transition_match_status(db_session, match, STATUS_RECOVERED, "CoordinatorAgent", "Recovered")

    # Cannot transition out of terminal Recovered
    with pytest.raises(InvalidStatusTransitionError):
        transition_match_status(db_session, match, STATUS_REJECTED, "Owner", "Cannot reject after recovery")


def test_timeline_ordering_and_completeness(client):
    now = datetime.utcnow().replace(microsecond=0)
    client.post(
        "/api/items",
        data={
            "item_type": "lost",
            "description": "Blue Hydroflask bottle with robotics sticker.",
            "event_time": (now - timedelta(hours=4)).isoformat(),
            "location": "Main Canteen",
            "contact_name": "Sam",
            "contact_email": "sam@campus.edu",
        },
    )
    client.post(
        "/api/items",
        data={
            "item_type": "found",
            "description": "Blue Hydroflask bottle with robotics sticker.",
            "event_time": (now - timedelta(hours=2)).isoformat(),
            "location": "Main Canteen",
            "held_at": "Library desk",
            "contact_name": "Lin",
            "contact_email": "lin@campus.edu",
        },
    )

    matches = client.get("/api/matches").json()
    assert matches
    match_id = matches[0]["id"]

    timeline = client.get(f"/api/matches/{match_id}/timeline").json()
    event_types = [ev["event_type"] for ev in timeline]
    assert event_types[0] == "reported"
    assert "matched" in event_types
    assert "questions_sent" in event_types
    ids = [ev["id"] for ev in timeline]
    assert ids == sorted(ids)
