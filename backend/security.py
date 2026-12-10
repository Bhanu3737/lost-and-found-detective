"""Security helpers: upload sanitization, perceptual hashing, rate limiting, and ID generation."""

from __future__ import annotations

import hashlib
import io
import json
import math
import re
import time
import uuid
from collections import defaultdict
from pathlib import Path
from typing import Iterable

from fastapi import HTTPException, Request, status
from PIL import Image, ImageFilter, ImageOps, UnidentifiedImageError

from backend.config import (
    ALLOWED_IMAGE_FORMATS,
    BLUR_RADIUS,
    MAX_IMAGE_BYTES,
    MAX_IMAGE_DIM,
    RATE_LIMIT_WINDOW_SECONDS,
    UPLOAD_DIR,
)

EMAIL_REGEX = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")

NAMED_COLORS: dict[str, tuple[int, int, int]] = {
    "black": (25, 25, 28),
    "white": (240, 240, 240),
    "silver": (185, 190, 198),
    "grey": (125, 128, 134),
    "red": (195, 45, 45),
    "blue": (42, 98, 188),
    "green": (46, 145, 78),
    "yellow": (225, 190, 48),
    "orange": (225, 120, 38),
    "brown": (125, 78, 45),
    "purple": (132, 65, 168),
    "pink": (222, 125, 165),
    "gold": (205, 168, 65),
}


def generate_id(prefix: str) -> str:
    """Generate a compact URL-safe unique identifier with a domain prefix."""
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def sanitize_text(value: str, max_length: int = 1000) -> str:
    """Strip control characters and normalize whitespace without corrupting plain text."""
    cleaned = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", value or "")
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned[:max_length]


def validate_email(email: str) -> str:
    """Validate and normalize an email address."""
    normalized = sanitize_text(email, 254).lower()
    if not EMAIL_REGEX.match(normalized):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Invalid contact email format.",
        )
    return normalized


class InMemoryRateLimiter:
    """Sliding-window per-IP, per-bucket rate limiter."""

    def __init__(self) -> None:
        self._hits: dict[tuple[str, str], list[float]] = defaultdict(list)

    def check_and_record(self, ip: str, bucket: str, limit: int, window_seconds: int = RATE_LIMIT_WINDOW_SECONDS) -> None:
        """Raise 429 if the IP exceeded limit in window; otherwise record this request."""
        now = time.monotonic()
        cutoff = now - window_seconds
        key = (ip or "unknown", bucket)
        recent = [ts for ts in self._hits[key] if ts > cutoff]
        if len(recent) >= limit:
            self._hits[key] = recent
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Rate limit exceeded for {bucket} (max {limit} per hour).",
            )
        recent.append(now)
        self._hits[key] = recent

    def reset(self) -> None:
        """Clear all recorded hits (useful for demo resets and tests)."""
        self._hits.clear()


rate_limiter = InMemoryRateLimiter()


def get_client_ip(request: Request) -> str:
    """Extract client IP address from the FastAPI request."""
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    if request.client and request.client.host:
        return request.client.host
    return "127.0.0.1"


def compute_dhash(img: Image.Image) -> str:
    """Compute a 64-bit difference hash (dHash) returned as 16 hex chars."""
    gray = img.convert("L").resize((9, 8), Image.Resampling.LANCZOS)
    pixels = list(gray.getdata())
    bits = 0
    for row in range(8):
        row_start = row * 9
        for col in range(8):
            left = pixels[row_start + col]
            right = pixels[row_start + col + 1]
            bits = (bits << 1) | (1 if left > right else 0)
    return f"{bits:016x}"


def phash_similarity(hash_a: str | None, hash_b: str | None) -> float:
    """Return similarity in [0.0, 1.0] from two 16-hex dHash strings."""
    if not hash_a or not hash_b or len(hash_a) != 16 or len(hash_b) != 16:
        return 0.0
    try:
        xor = int(hash_a, 16) ^ int(hash_b, 16)
    except ValueError:
        return 0.0
    distance = xor.bit_count()
    return max(0.0, 1.0 - (distance / 64.0))


def compute_color_histogram(img: Image.Image) -> list[float]:
    """Compute a normalized 64-bin (4x4x4) RGB color histogram using Pillow."""
    small = img.convert("RGB").resize((64, 64), Image.Resampling.BILINEAR)
    bins = [0.0] * 64
    for r, g, b in small.getdata():
        idx = ((r >> 6) << 4) | ((g >> 6) << 2) | (b >> 6)
        bins[idx] += 1.0
    norm = math.sqrt(sum(v * v for v in bins))
    if norm == 0.0:
        return bins
    return [round(v / norm, 6) for v in bins]


def histogram_similarity(hist_a: Iterable[float] | None, hist_b: Iterable[float] | None) -> float:
    """Compute cosine similarity between two normalized color histograms."""
    if not hist_a or not hist_b:
        return 0.0
    a = list(hist_a)
    b = list(hist_b)
    if len(a) != len(b) or not a:
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    return max(0.0, min(1.0, dot))


def detect_dominant_color(img: Image.Image) -> str:
    """Estimate dominant color name from the center crop of an image."""
    w, h = img.size
    crop = img.convert("RGB").crop((int(w * 0.2), int(h * 0.2), max(1, int(w * 0.8)), max(1, int(h * 0.8))))
    small = crop.resize((24, 24), Image.Resampling.BILINEAR)
    pixels = list(small.getdata())
    if not pixels:
        return "unknown"
    avg_r = sum(p[0] for p in pixels) / len(pixels)
    avg_g = sum(p[1] for p in pixels) / len(pixels)
    avg_b = sum(p[2] for p in pixels) / len(pixels)

    best_name = "unknown"
    best_dist = float("inf")
    for name, (nr, ng, nb) in NAMED_COLORS.items():
        dist = (avg_r - nr) ** 2 + (avg_g - ng) ** 2 + (avg_b - nb) ** 2
        if dist < best_dist:
            best_dist = dist
            best_name = name
    return best_name


def extract_image_features_from_bytes(raw_bytes: bytes) -> dict:
    """Extract pHash, histogram, and dominant color from validated image bytes."""
    with Image.open(io.BytesIO(raw_bytes)) as img:
        rgb = ImageOps.exif_transpose(img).convert("RGB")
        return {
            "phash": compute_dhash(rgb),
            "histogram": compute_color_histogram(rgb),
            "dominant_color": detect_dominant_color(rgb),
        }


def process_and_save_upload(raw_bytes: bytes, upload_dir: Path = UPLOAD_DIR) -> dict:
    """
    Validate real image type, enforce size limit, strip EXIF/GPS metadata,
    resize to max 1280px, save under a random UUID filename, and create a blurred thumbnail.
    """
    if len(raw_bytes) == 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Uploaded file is empty.")
    if len(raw_bytes) > MAX_IMAGE_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"Image exceeds maximum allowed size of {MAX_IMAGE_BYTES // (1024 * 1024)} MB.",
        )

    try:
        with Image.open(io.BytesIO(raw_bytes)) as probe:
            probe.verify()
        with Image.open(io.BytesIO(raw_bytes)) as img:
            fmt = (img.format or "").upper()
            if fmt not in ALLOWED_IMAGE_FORMATS:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Unsupported image format. Only JPG, PNG, and WEBP are allowed.",
                )
            # Apply EXIF orientation before stripping all EXIF/GPS metadata
            clean = ImageOps.exif_transpose(img)
            if fmt == "JPEG" or clean.mode not in ("RGB", "RGBA"):
                clean = clean.convert("RGB")
            elif clean.mode == "RGBA":
                # Composite onto clean white background for consistent JPEG/WEBP or keep RGB
                bg = Image.new("RGB", clean.size, (255, 255, 255))
                bg.paste(clean, mask=clean.split()[3])
                clean = bg

            clean.thumbnail((MAX_IMAGE_DIM, MAX_IMAGE_DIM), Image.Resampling.LANCZOS)

            ext = "jpg" if fmt == "JPEG" else fmt.lower()
            uid = uuid.uuid4().hex
            filename = f"{uid}.{ext}"
            blurred_filename = f"blur_{uid}.jpg"

            upload_dir.mkdir(parents=True, exist_ok=True)
            out_path = upload_dir / filename
            blur_path = upload_dir / blurred_filename

            # Save without exif/icc/metadata so EXIF and GPS tags are completely stripped
            save_format = "JPEG" if ext == "jpg" else fmt
            clean_bytes_buf = io.BytesIO()
            clean.save(clean_bytes_buf, format=save_format, quality=88)
            sanitized_bytes = clean_bytes_buf.getvalue()
            out_path.write_bytes(sanitized_bytes)

            # Create blurred thumbnail for public FOUND views
            thumb = clean.copy()
            thumb.thumbnail((400, 400), Image.Resampling.BILINEAR)
            blurred = thumb.filter(ImageFilter.GaussianBlur(radius=BLUR_RADIUS))
            blurred.save(blur_path, format="JPEG", quality=75)

            phash = compute_dhash(clean)
            histogram = compute_color_histogram(clean)
            dominant_color = detect_dominant_color(clean)
    except HTTPException:
        raise
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or corrupted image file.",
        ) from exc

    return {
        "filename": filename,
        "blurred_filename": blurred_filename,
        "phash": phash,
        "histogram_json": json.dumps(histogram),
        "dominant_color": dominant_color,
        "sanitized_bytes": sanitized_bytes,
    }


def hash_bytes(data: bytes) -> str:
    """Return SHA-256 hex digest for deterministic seeding."""
    return hashlib.sha256(data).hexdigest()
