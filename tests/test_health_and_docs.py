"""Smoke tests: health endpoint and OpenAPI route coverage."""
from fastapi.testclient import TestClient

from backend.main import app

client = TestClient(app)


def test_health_reports_mode():
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json().get("mode") in {"mock", "gemini"}


def test_openapi_lists_core_routes():
    paths = client.get("/openapi.json").json()["paths"]
    for route in ["/api/items", "/api/matches", "/api/health", "/api/stats",
                  "/api/notifications", "/api/activity-log"]:
        assert route in paths
