"""Abstract interface for AI providers (Gemini and deterministic MOCK)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from backend.schemas import (
    ImageComparisonResult,
    IntakeExtraction,
    ParsedSearchFilters,
    VerificationGradeResult,
    VerificationQuestionInternal,
)


class AIClient(ABC):
    """Unified interface for extraction, embeddings, image comparison, verification, and search."""

    @abstractmethod
    def extract_item_attributes(
        self, image_bytes: bytes | None, description: str, item_type: str
    ) -> tuple[IntakeExtraction, str]:
        """Extract structured item attributes. Returns (result, ai_mode)."""

    @abstractmethod
    def embed_text(self, text: str) -> tuple[list[float] | None, str]:
        """Generate an embedding vector for semantic matching. Returns (vector_or_none, ai_mode)."""

    @abstractmethod
    def compare_images(
        self,
        lost_img_bytes: bytes | None,
        found_img_bytes: bytes | None,
        lost_meta: dict[str, Any],
        found_meta: dict[str, Any],
    ) -> tuple[ImageComparisonResult, str]:
        """Compare two item images/representations to check if they show the same object."""

    @abstractmethod
    def generate_verification_questions(
        self, found_item_data: dict[str, Any], lost_item_data: dict[str, Any]
    ) -> tuple[list[VerificationQuestionInternal], str]:
        """Generate 2-3 verification questions plus 1 trap question without revealing answers."""

    @abstractmethod
    def generate_detective_questions(
        self,
        found_img_bytes: bytes | None,
        found_meta: dict[str, Any],
        lost_meta: dict[str, Any],
    ) -> tuple[list[VerificationQuestionInternal], str]:
        """Generate 2-3 photo-based ownership questions plus 1 trap question from the found photo."""

    @abstractmethod
    def grade_verification(
        self,
        questions: list[dict[str, Any]],
        user_answers: list[dict[str, str]],
        found_item_data: dict[str, Any],
    ) -> tuple[VerificationGradeResult, str]:
        """Grade claimant answers with trap-question red flag and risk scoring."""

    @abstractmethod
    def parse_search_query(self, query: str) -> tuple[ParsedSearchFilters, str]:
        """Parse a natural-language search query into structured item filters."""

    @abstractmethod
    def generate_hotspot_insight(self, hotspot_summary: dict[str, Any]) -> tuple[str, str]:
        """Generate a one-line insight from campus hotspot statistics."""
