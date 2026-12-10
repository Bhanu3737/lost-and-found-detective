"""IntakeAgent: extracts structured attributes and embeddings from item reports."""

from __future__ import annotations

import json
from sqlalchemy.orm import Session

from backend.ai.base import AIClient
from backend.db import Item
from backend.services.activity_log import log_activity


class IntakeAgent:
    """Extracts structured attributes, private details, and text embeddings for an item."""

    def __init__(self, ai_client: AIClient) -> None:
        self._ai = ai_client

    def run(self, db: Session, item: Item, image_bytes: bytes | None = None) -> Item:
        """Process a newly reported item and persist extracted attributes."""
        extraction, ai_mode = self._ai.extract_item_attributes(
            image_bytes=image_bytes,
            description=item.description,
            item_type=item.item_type,
        )

        item.category = extraction.category
        item.color = extraction.color
        item.brand = extraction.brand
        item.condition = extraction.condition
        item.distinguishing_features = json.dumps(extraction.distinguishing_features)
        item.private_details = json.dumps(extraction.private_details)
        item.normalized_summary = extraction.normalized_summary
        item.extraction_confidence = extraction.extraction_confidence

        embed_input = (
            f"{extraction.category} {extraction.color} {extraction.brand} "
            f"{extraction.normalized_summary} {' '.join(extraction.distinguishing_features)}"
        )
        embedding, embed_mode = self._ai.embed_text(embed_input)
        if embedding:
            item.embedding_json = json.dumps(embedding)

        effective_mode = ai_mode if ai_mode != "gemini" else embed_mode

        # Keep Activity Log privacy-safe for found items (do not log raw private_details or brand)
        if item.item_type == "found":
            reasoning = (
                f"Classified found item into category '{item.category}' at zone '{item.location_zone}' "
                f"(confidence {int(item.extraction_confidence * 100)}%); secured private attributes for verification."
            )
        else:
            reasoning = (
                f"Extracted lost item attributes: category='{item.category}', color='{item.color}', "
                f"brand='{item.brand}' (confidence {int(item.extraction_confidence * 100)}%)."
            )

        log_activity(
            db,
            agent_name="IntakeAgent",
            action=f"Processed {item.item_type} report",
            reasoning=reasoning,
            item_id=item.id,
            ai_mode=effective_mode,
        )
        db.flush()
        return item
