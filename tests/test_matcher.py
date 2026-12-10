"""Tests for MatcherAgent scoring weights, category cap, time rule, location adjacency, and ImageComparator gating."""

from __future__ import annotations

from datetime import datetime, timedelta
from unittest.mock import MagicMock

from backend.agents.matcher import (
    compute_location_score,
    compute_time_score,
    score_pair,
)
from backend.ai.mock_client import MockAIClient
from backend.config import CATEGORY_MISMATCH_CAP, LOCATION_ZONES
from backend.db import Item
from backend.schemas import ImageComparisonResult


def _make_item(**kwargs) -> Item:
    defaults = {
        "id": "itm_test",
        "item_type": "lost",
        "description": "Black Dell XPS 13 laptop with sunset sticker",
        "event_time": datetime(2026, 12, 9, 14, 0, 0),
        "location": "Library",
        "location_zone": LOCATION_ZONES["Library"],
        "contact_name": "Alice",
        "contact_email": "alice@campus.edu",
        "category": "Electronics",
        "color": "black",
        "brand": "Dell",
        "condition": "good",
        "normalized_summary": "black Dell Electronics: Dell XPS 13 laptop with sunset sticker",
        "distinguishing_features": '["sunset sticker"]',
        "private_details": '["SN-1234"]',
    }
    defaults.update(kwargs)
    return Item(**defaults)


def test_weights_and_strong_match():
    t0 = datetime(2026, 12, 9, 14, 0, 0)
    lost = _make_item(id="itm_l1", item_type="lost", event_time=t0, location="Library")
    found = _make_item(id="itm_f1", item_type="found", event_time=t0 + timedelta(hours=2), location="Library")

    res = score_pair(lost, found, ai_client=MockAIClient(), run_image_comparator=True)
    assert res["location"] == 1.0
    assert res["time"] > 0.95
    assert res["total"] >= 75.0
    assert res["image_compare"] is not None


def test_category_mismatch_hard_cap():
    t0 = datetime(2026, 12, 9, 14, 0, 0)
    lost = _make_item(id="itm_l2", item_type="lost", category="Electronics", event_time=t0, location="Library")
    found = _make_item(id="itm_f2", item_type="found", category="Drinkware", event_time=t0 + timedelta(hours=1), location="Library")

    res = score_pair(lost, found, ai_client=MockAIClient(), run_image_comparator=True)
    assert res["total"] <= CATEGORY_MISMATCH_CAP
    assert "category mismatch" in res["explanation"].lower()


def test_time_rule_found_before_lost_returns_zero():
    t0 = datetime(2026, 12, 9, 14, 0, 0)
    score, diff = compute_time_score(t0, t0 - timedelta(hours=2))
    assert score == 0.0
    assert diff < 0

    score_after, _ = compute_time_score(t0, t0 + timedelta(hours=72))
    assert 0.35 < score_after < 0.38


def test_location_adjacency_and_zone_partial_credit():
    s_same, _ = compute_location_score("Library", "Library")
    s_adj, _ = compute_location_score("Library", "CS Building")
    s_zone, _ = compute_location_score("Sports Complex", "Bus Stop")
    s_far, _ = compute_location_score("Hostel A", "Auditorium")

    assert s_same == 1.0
    assert s_adj == 0.6
    assert s_zone == 0.2
    assert s_far == 0.0


def test_image_comparator_threshold_gating():
    t0 = datetime(2026, 12, 9, 14, 0, 0)
    lost = _make_item(id="itm_l3", item_type="lost", event_time=t0, location="Library")
    found_strong = _make_item(id="itm_f3", item_type="found", event_time=t0 + timedelta(hours=1), location="Library")
    found_weak = _make_item(
        id="itm_f4",
        item_type="found",
        category="Clothing & Accessories",
        color="yellow",
        brand="unknown",
        description="Yellow umbrella",
        normalized_summary="yellow Clothing: umbrella",
        event_time=t0 - timedelta(hours=5),
        location="Parking Lot",
        location_zone=LOCATION_ZONES["Parking Lot"],
    )

    spy_ai = MagicMock(wraps=MockAIClient())
    spy_ai.compare_images.return_value = (
        ImageComparisonResult(
            same_object="yes",
            confidence=0.9,
            matching_features=["Same Dell chassis"],
            differing_features=[],
            reasoning="Confirmed match",
        ),
        "mock",
    )

    # Strong candidate pre_score >= 45 -> calls compare_images
    res_high = score_pair(lost, found_strong, ai_client=spy_ai, run_image_comparator=True)
    assert spy_ai.compare_images.call_count == 1
    assert res_high["image"] == 0.9

    # Weak candidate pre_score < 45 -> skips compare_images
    spy_ai.compare_images.reset_mock()
    res_low = score_pair(lost, found_weak, ai_client=spy_ai, run_image_comparator=True)
    assert spy_ai.compare_images.call_count == 0
    assert res_low["image_compare"] is None
