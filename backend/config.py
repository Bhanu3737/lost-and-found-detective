"""Central configuration, constants, scoring weights, and campus topology."""

from __future__ import annotations

import os
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

APP_NAME = "Lost & Found Detective"
APP_VERSION = "1.0.0"

# Storage paths
ON_VERCEL: bool = bool(os.getenv("VERCEL"))
_DATA_DIR: Path = Path("/tmp") if ON_VERCEL else BASE_DIR
DATABASE_URL: str = os.getenv("DATABASE_URL", f"sqlite:///{(_DATA_DIR / 'lost_and_found.db').as_posix()}")
UPLOAD_DIR: Path = Path(os.getenv("UPLOAD_DIR", str(_DATA_DIR / "uploads")))
FRONTEND_DIR: Path = BASE_DIR / "frontend"

# AI configuration (never hardcode model names)
def get_gemini_api_key() -> str:
    """Return configured Gemini API key (empty string if unset)."""
    return os.getenv("GEMINI_API_KEY", "").strip()


def get_gemini_model() -> str:
    """Return configured Gemini generation model name."""
    return os.getenv("GEMINI_MODEL", "gemini-2.0-flash").strip() or "gemini-2.0-flash"


def get_gemini_embed_model() -> str:
    """Return configured Gemini embedding model name."""
    return os.getenv("GEMINI_EMBED_MODEL", "text-embedding-004").strip() or "text-embedding-004"


def is_demo_mode() -> bool:
    """Return True if demo reset endpoint is enabled."""
    return os.getenv("DEMO_MODE", "1").strip() == "1"


def get_ai_mode() -> str:
    """Return 'gemini' when GEMINI_API_KEY is configured, else 'mock'."""
    return "gemini" if get_gemini_api_key() else "mock"


# Matching & scoring constants
MATCH_THRESHOLD: float = float(os.getenv("MATCH_THRESHOLD", "60"))
MIN_CANDIDATE_MATCH_SCORE: float = 30.0
IMAGE_COMPARE_PRESCORE_THRESHOLD: float = 45.0
SCORING_WEIGHTS: dict[str, float] = {
    "text": 0.40,
    "image": 0.25,
    "time": 0.20,
    "location": 0.15,
}
CATEGORY_MISMATCH_CAP: float = 25.0
TIME_DECAY_HOURS: float = 72.0
MAX_TOP_MATCHES: int = 3

# Verification & security limits
MAX_VERIFICATION_ATTEMPTS: int = 3
MAX_VERIFICATION_QUESTIONS: int = 5
LOCKOUT_HOURS: int = 24
VERIFICATION_PASS_SCORE: float = 65.0

MAX_IMAGE_BYTES: int = 5 * 1024 * 1024  # 5 MB
MAX_IMAGE_DIM: int = 1280
ALLOWED_IMAGE_FORMATS: set[str] = {"JPEG", "PNG", "WEBP"}
BLUR_RADIUS: int = 18

RATE_LIMIT_WINDOW_SECONDS: int = 3600
RATE_LIMIT_SUBMIT_PER_HOUR: int = 10
RATE_LIMIT_VERIFY_PER_HOUR: int = 20
RATE_LIMIT_PREVIEW_PER_HOUR: int = 30

DUPLICATE_SIMILARITY_THRESHOLD: float = 0.85
DUPLICATE_LOOKBACK_DAYS: int = 7
SUSPICIOUS_CLAIMANT_24H_LIMIT: int = 3

# Campus locations, zones, and adjacency map
CAMPUS_LOCATIONS: list[str] = [
    "Library",
    "Main Canteen",
    "Admin Block",
    "CS Building",
    "Sports Complex",
    "Hostel A",
    "Hostel B",
    "Parking Lot",
    "Auditorium",
    "Bus Stop",
]

LOCATION_ZONES: dict[str, str] = {
    "Library": "Academic Core",
    "CS Building": "Academic Core",
    "Admin Block": "Academic Core",
    "Auditorium": "Academic Core",
    "Main Canteen": "Student Hub",
    "Sports Complex": "Athletics & Transit",
    "Parking Lot": "Athletics & Transit",
    "Bus Stop": "Athletics & Transit",
    "Hostel A": "Residential Zone",
    "Hostel B": "Residential Zone",
}

LOCATION_ADJACENCY: dict[str, set[str]] = {
    "Library": {"CS Building", "Admin Block", "Auditorium"},
    "CS Building": {"Library", "Admin Block", "Main Canteen"},
    "Admin Block": {"Library", "CS Building", "Auditorium", "Bus Stop"},
    "Auditorium": {"Library", "Admin Block", "Parking Lot"},
    "Main Canteen": {"CS Building", "Hostel A", "Hostel B", "Sports Complex"},
    "Sports Complex": {"Main Canteen", "Hostel A", "Parking Lot"},
    "Hostel A": {"Hostel B", "Main Canteen", "Sports Complex"},
    "Hostel B": {"Hostel A", "Main Canteen", "Bus Stop"},
    "Parking Lot": {"Sports Complex", "Bus Stop", "Auditorium"},
    "Bus Stop": {"Admin Block", "Hostel B", "Parking Lot"},
}

LOCATION_PARTIAL_ADJACENT: float = 0.6
LOCATION_PARTIAL_ZONE: float = 0.2

HELD_AT_OPTIONS: list[str] = [
    "Finder keeps it",
    "Security office",
    "Library desk",
]

HANDOVER_PLACES: list[str] = [
    "Library desk",
    "Security office",
]

CATEGORIES: list[str] = [
    "Electronics",
    "Bags & Wallets",
    "Keys & Cards",
    "Drinkware",
    "Books & Stationery",
    "Clothing & Accessories",
    "Jewelry & Watches",
    "Other",
]

# Statuses
STATUS_REPORTED = "Reported"
STATUS_MATCHED = "Matched"
STATUS_VERIFIED = "Verified"
STATUS_HANDOVER_SCHEDULED = "Handover Scheduled"
STATUS_RECOVERED = "Recovered"
STATUS_REJECTED = "Rejected"
STATUS_LOCKED = "Locked"

VERIFIED_OR_LATER_STATUSES: set[str] = {
    STATUS_VERIFIED,
    STATUS_HANDOVER_SCHEDULED,
    STATUS_RECOVERED,
}
