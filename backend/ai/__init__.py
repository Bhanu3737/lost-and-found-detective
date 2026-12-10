"""AI client interface and factory selecting Gemini or deterministic MOCK mode."""

from backend.ai.base import AIClient
from backend.ai.gemini_client import GeminiAIClient
from backend.ai.mock_client import MockAIClient
from backend.config import get_gemini_api_key


def get_ai_client() -> AIClient:
    """Return GeminiAIClient if GEMINI_API_KEY is set, otherwise MockAIClient."""
    if get_gemini_api_key():
        return GeminiAIClient()
    return MockAIClient()


__all__ = ["AIClient", "GeminiAIClient", "MockAIClient", "get_ai_client"]
