"""Google Gemini AI client using google-genai SDK with automatic MOCK fallback."""

from __future__ import annotations

import json
import logging
from typing import Any

from google import genai
from google.genai import types

from backend.ai.base import AIClient
from backend.ai.mock_client import MockAIClient
from backend.config import get_gemini_api_key, get_gemini_embed_model, get_gemini_model
from backend.schemas import (
    ImageComparisonResult,
    IntakeExtraction,
    ParsedSearchFilters,
    VerificationGradeResult,
    VerificationQuestionInternal,
)

logger = logging.getLogger(__name__)


class GeminiAIClient(AIClient):
    """Gemini client that falls back cleanly to MockAIClient on any runtime error."""

    def __init__(self) -> None:
        self._mock = MockAIClient()
        self._client = genai.Client(api_key=get_gemini_api_key())

    def _model(self) -> str:
        return get_gemini_model()

    def _embed_model(self) -> str:
        return get_gemini_embed_model()

    def extract_item_attributes(
        self, image_bytes: bytes | None, description: str, item_type: str
    ) -> tuple[IntakeExtraction, str]:
        prompt = (
            f"Analyze this campus {item_type} item report. Extract structured attributes strictly as JSON.\n"
            f"Category must be one of: Electronics, Bags & Wallets, Keys & Cards, Drinkware, "
            f"Books & Stationery, Clothing & Accessories, Jewelry & Watches, Other.\n"
            f"Put serial numbers, stickers, scratches, lock-screen wallpapers, and contents into private_details.\n"
            f"Description: {description}"
        )

        # Try vision + text with 1 retry on bad JSON, then text-only, then MOCK fallback
        for use_image in ([True, True, False] if image_bytes else [False, False]):
            try:
                contents: list[Any] = [prompt]
                if use_image and image_bytes:
                    contents.append(types.Part.from_bytes(data=image_bytes, mime_type="image/jpeg"))
                response = self._client.models.generate_content(
                    model=self._model(),
                    contents=contents,
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json",
                        response_schema=IntakeExtraction,
                        temperature=0.1,
                    ),
                )
                parsed = IntakeExtraction.model_validate_json(response.text or "")
                return parsed, "gemini"
            except Exception as exc:
                logger.warning("Gemini intake attempt failed (use_image=%s): %s", use_image, type(exc).__name__)
                continue

        res, _ = self._mock.extract_item_attributes(image_bytes, description, item_type)
        return res, "fallback"

    def embed_text(self, text: str) -> tuple[list[float] | None, str]:
        try:
            response = self._client.models.embed_content(
                model=self._embed_model(),
                contents=text,
            )
            if response.embeddings and response.embeddings[0].values:
                return list(response.embeddings[0].values), "gemini"
        except Exception as exc:
            logger.warning("Gemini embed_text failed: %s", type(exc).__name__)
        return None, "fallback"

    def compare_images(
        self,
        lost_img_bytes: bytes | None,
        found_img_bytes: bytes | None,
        lost_meta: dict[str, Any],
        found_meta: dict[str, Any],
    ) -> tuple[ImageComparisonResult, str]:
        if not (lost_img_bytes and found_img_bytes):
            res, _ = self._mock.compare_images(lost_img_bytes, found_img_bytes, lost_meta, found_meta)
            return res, "mock"

        prompt = (
            "Compare these two campus lost-and-found photos and decide whether they depict the same physical object.\n"
            f"Lost item metadata: category={lost_meta.get('category')}, color={lost_meta.get('color')}, brand={lost_meta.get('brand')}.\n"
            f"Found item metadata: category={found_meta.get('category')}, color={found_meta.get('color')}, brand={found_meta.get('brand')}.\n"
            "Return strict JSON matching the schema."
        )
        try:
            response = self._client.models.generate_content(
                model=self._model(),
                contents=[
                    prompt,
                    types.Part.from_bytes(data=lost_img_bytes, mime_type="image/jpeg"),
                    types.Part.from_bytes(data=found_img_bytes, mime_type="image/jpeg"),
                ],
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=ImageComparisonResult,
                    temperature=0.1,
                ),
            )
            parsed = ImageComparisonResult.model_validate_json(response.text or "")
            return parsed, "gemini"
        except Exception as exc:
            logger.warning("Gemini compare_images failed: %s", type(exc).__name__)
            res, _ = self._mock.compare_images(lost_img_bytes, found_img_bytes, lost_meta, found_meta)
            return res, "fallback"

    def generate_verification_questions(
        self, found_item_data: dict[str, Any], lost_item_data: dict[str, Any]
    ) -> tuple[list[VerificationQuestionInternal], str]:
        prompt = (
            "Generate 3 ownership verification questions plus 1 trap question for a lost-and-found claim.\n"
            "Rules:\n"
            "1. Derive questions from the found item's private details WITHOUT revealing or hinting at the answers.\n"
            "2. Include 1 multiple-choice question with plausible distractors and 1-2 free-text questions.\n"
            "3. Include 1 trap question (is_trap=true) asking about a plausible detail that is NOT true for the found item, "
            "with options including 'None of these / not applicable' as correct_answer.\n"
            f"Found item private details: {json.dumps(found_item_data.get('private_details', []))}\n"
            f"Found item brand={found_item_data.get('brand')}, color={found_item_data.get('color')}, "
            f"category={found_item_data.get('category')}.\n"
            "Return a JSON array of VerificationQuestionInternal objects."
        )
        try:
            response = self._client.models.generate_content(
                model=self._model(),
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=list[VerificationQuestionInternal],
                    temperature=0.2,
                ),
            )
            raw_list = json.loads(response.text or "[]")
            questions = [VerificationQuestionInternal.model_validate(item) for item in raw_list]
            if len(questions) >= 2:
                return questions, "gemini"
        except Exception as exc:
            logger.warning("Gemini generate_verification_questions failed: %s", type(exc).__name__)

        res, _ = self._mock.generate_verification_questions(found_item_data, lost_item_data)
        return res, "fallback"

    def generate_detective_questions(
        self,
        found_img_bytes: bytes | None,
        found_meta: dict[str, Any],
        lost_meta: dict[str, Any],
    ) -> tuple[list[VerificationQuestionInternal], str]:
        prompt = (
            "You are a Lost & Found Detective inspecting the FOUND item to quiz a claimant.\n"
            "Generate 2 photo-based ownership questions about subtle visible details (sticker/strap/case color, "
            "corner mark/scratch side, attachment) PLUS 1 trap question (is_trap=true) about a plausible detail "
            "that is NOT on the item (with 'None of these / not applicable' as correct_answer).\n"
            "Rules:\n"
            "1. Never reveal or hint at the answer in the question prompt.\n"
            "2. Set source='detective' on every item.\n"
            f"Found item metadata: category={found_meta.get('category')}, color={found_meta.get('color')}, "
            f"brand={found_meta.get('brand')}, features={json.dumps(found_meta.get('distinguishing_features', []))}.\n"
            "Return a strict JSON array of VerificationQuestionInternal objects."
        )

        for attempt in (1, 2):
            try:
                contents: list[Any] = [prompt]
                if found_img_bytes:
                    contents.append(types.Part.from_bytes(data=found_img_bytes, mime_type="image/jpeg"))
                response = self._client.models.generate_content(
                    model=self._model(),
                    contents=contents,
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json",
                        response_schema=list[VerificationQuestionInternal],
                        temperature=0.2,
                    ),
                )
                raw_list = json.loads(response.text or "[]")
                questions = [
                    VerificationQuestionInternal.model_validate({**item, "source": "detective"})
                    for item in raw_list
                ]
                if len(questions) >= 2:
                    return questions, "gemini"
            except Exception as exc:
                logger.warning("Gemini generate_detective_questions attempt %s failed: %s", attempt, type(exc).__name__)

        res, _ = self._mock.generate_detective_questions(found_img_bytes, found_meta, lost_meta)
        return res, "fallback"

    def grade_verification(
        self,
        questions: list[dict[str, Any]],
        user_answers: list[dict[str, str]],
        found_item_data: dict[str, Any],
    ) -> tuple[VerificationGradeResult, str]:
        prompt = (
            "Grade the claimant's verification answers.\n"
            "Be lenient on phrasing/wording, strict on factual details (brands, numbers, colors, contents).\n"
            "If the claimant answers affirmatively to a question with is_trap=true (anything other than 'None of these / not applicable' or 'no'), "
            "add a red flag. If trap fails and score < 60, set risk_level='high' and passed=false.\n"
            f"Questions: {json.dumps(questions)}\n"
            f"User answers: {json.dumps(user_answers)}\n"
            "Return strict JSON matching VerificationGradeResult."
        )
        try:
            response = self._client.models.generate_content(
                model=self._model(),
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=VerificationGradeResult,
                    temperature=0.1,
                ),
            )
            parsed = VerificationGradeResult.model_validate_json(response.text or "")
            return parsed, "gemini"
        except Exception as exc:
            logger.warning("Gemini grade_verification failed: %s", type(exc).__name__)
            res, _ = self._mock.grade_verification(questions, user_answers, found_item_data)
            return res, "fallback"

    def parse_search_query(self, query: str) -> tuple[ParsedSearchFilters, str]:
        prompt = (
            "Parse this campus lost-and-found natural language search query into structured filters JSON.\n"
            "Known locations: Library, Main Canteen, Admin Block, CS Building, Sports Complex, Hostel A, Hostel B, Parking Lot, Auditorium, Bus Stop.\n"
            "Known categories: Electronics, Bags & Wallets, Keys & Cards, Drinkware, Books & Stationery, Clothing & Accessories, Jewelry & Watches, Other.\n"
            f"Query: {query}"
        )
        try:
            response = self._client.models.generate_content(
                model=self._model(),
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=ParsedSearchFilters,
                    temperature=0.0,
                ),
            )
            parsed = ParsedSearchFilters.model_validate_json(response.text or "")
            return parsed, "gemini"
        except Exception as exc:
            logger.warning("Gemini parse_search_query failed: %s", type(exc).__name__)
            res, _ = self._mock.parse_search_query(query)
            return res, "fallback"

    def generate_hotspot_insight(self, hotspot_summary: dict[str, Any]) -> tuple[str, str]:
        prompt = (
            "Write a single concise sentence summarizing the main campus lost-and-found pattern from these stats:\n"
            f"{json.dumps(hotspot_summary)}"
        )
        try:
            response = self._client.models.generate_content(
                model=self._model(),
                contents=prompt,
                config=types.GenerateContentConfig(temperature=0.2),
            )
            text = (response.text or "").strip().splitlines()[0]
            if text:
                return text, "gemini"
        except Exception as exc:
            logger.warning("Gemini generate_hotspot_insight failed: %s", type(exc).__name__)

        res, _ = self._mock.generate_hotspot_insight(hotspot_summary)
        return res, "fallback"
