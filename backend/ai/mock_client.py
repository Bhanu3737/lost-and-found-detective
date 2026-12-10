"""Deterministic rule-based & Pillow-assisted MOCK AI implementation."""

from __future__ import annotations

import hashlib
import random
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from backend.ai.base import AIClient
from backend.config import CAMPUS_LOCATIONS, CATEGORIES, VERIFICATION_PASS_SCORE
from backend.schemas import (
    ImageComparisonResult,
    IntakeExtraction,
    ParsedSearchFilters,
    VerificationGradeResult,
    VerificationQuestionInternal,
)
from backend.security import (
    extract_image_features_from_bytes,
    histogram_similarity,
    phash_similarity,
)

CATEGORY_KEYWORDS: dict[str, list[str]] = {
    "Electronics": [
        "laptop", "macbook", "notebook", "phone", "iphone", "android", "tablet",
        "ipad", "charger", "earbuds", "airpods", "headphones", "mouse", "keyboard",
        "usb", "drive", "calculator", "smartwatch", "camera", "powerbank", "speaker",
    ],
    "Drinkware": [
        "bottle", "hydroflask", "hydro flask", "flask", "tumbler", "thermos", "mug",
        "cup", "stanley", "yeti", "canteen", "water bottle",
    ],
    "Keys & Cards": [
        "key", "keys", "keychain", "lanyard", "id card", "student id", "badge",
        "access card", "fob", "keyfob", "wallet card", "metro card",
    ],
    "Bags & Wallets": [
        "wallet", "backpack", "bag", "purse", "tote", "satchel", "duffel", "pouch",
        "briefcase", "sleeve", "case", "handbag", "cardholder",
    ],
    "Books & Stationery": [
        "book", "textbook", "notebook", "binder", "journal", "pen", "pencil case",
        "notes", "folder", "sketchbook",
    ],
    "Clothing & Accessories": [
        "jacket", "hoodie", "sweater", "coat", "scarf", "cap", "hat", "glasses",
        "sunglasses", "umbrella", "gloves", "beanie", "shoes",
    ],
    "Jewelry & Watches": [
        "watch", "ring", "necklace", "bracelet", "earring", "pendant", "chain",
    ],
}

COLOR_KEYWORDS: list[str] = [
    "black", "blue", "navy", "red", "crimson", "silver", "grey", "gray",
    "white", "green", "yellow", "orange", "brown", "tan", "purple", "pink", "gold",
]

COLOR_NORMALIZATION: dict[str, str] = {
    "gray": "grey",
    "navy": "blue",
    "crimson": "red",
    "tan": "brown",
}

KNOWN_BRANDS: list[str] = [
    "Dell", "Apple", "HP", "Lenovo", "Samsung", "Sony", "Hydroflask", "Yeti",
    "Stanley", "Nike", "Adidas", "Casio", "Fossil", "Logitech", "Anker", "JBL",
    "Asus", "Acer", "Ray-Ban", "JanSport", "Herschel", "North Face", "Bose",
    "Sennheiser", "ThinkPad", "XPS", "MacBook", "iPhone", "Timex", "Seiko",
]

BRAND_DISTRACTORS: dict[str, list[str]] = {
    "Electronics": ["Dell", "HP", "Lenovo", "Apple", "Asus", "Acer", "Samsung", "Sony"],
    "Drinkware": ["Hydroflask", "Yeti", "Stanley", "Contigo", "Nalgene", "CamelBak"],
    "Bags & Wallets": ["JanSport", "Herschel", "North Face", "Nike", "Fossil", "Bellroy"],
    "Keys & Cards": ["Yale", "MasterLock", "Schlage", "Generic"],
    "Clothing & Accessories": ["Nike", "Adidas", "North Face", "Ray-Ban", "Uniqlo"],
    "Jewelry & Watches": ["Casio", "Fossil", "Timex", "Seiko", "Apple"],
    "Books & Stationery": ["Moleskine", "Oxford", "Pearson", "McGraw-Hill"],
    "Other": ["Generic", "Unbranded", "Custom"],
}

STOPWORDS: set[str] = {
    "the", "a", "an", "and", "or", "with", "on", "in", "at", "to", "of", "for",
    "is", "it", "my", "has", "have", "had", "near", "by", "from", "this", "that",
    "found", "lost", "item", "inside", "outside", "small", "large", "very",
}


def _seeded_rng(*parts: str) -> random.Random:
    joined = "|".join(parts)
    digest = hashlib.sha256(joined.encode("utf-8")).hexdigest()
    return random.Random(int(digest[:16], 16))


def _tokenize(text: str) -> list[str]:
    return [t for t in re.findall(r"[a-z0-9]+", text.lower()) if t not in STOPWORDS and len(t) > 1]


class MockAIClient(AIClient):
    """Deterministic, zero-network MOCK AI implementation."""

    def extract_item_attributes(
        self, image_bytes: bytes | None, description: str, item_type: str
    ) -> tuple[IntakeExtraction, str]:
        text_lower = description.lower()

        # 1. Category detection
        category = "Other"
        best_hits = 0
        for cat, kws in CATEGORY_KEYWORDS.items():
            hits = sum(1 for kw in kws if re.search(rf"\b{re.escape(kw)}\b", text_lower))
            if hits > best_hits:
                best_hits = hits
                category = cat

        # 2. Color detection (text first, then Pillow dominant color)
        color = "unknown"
        for c in COLOR_KEYWORDS:
            if re.search(rf"\b{re.escape(c)}\b", text_lower):
                color = COLOR_NORMALIZATION.get(c, c)
                break
        if color == "unknown" and image_bytes:
            try:
                feats = extract_image_features_from_bytes(image_bytes)
                color = feats.get("dominant_color", "unknown")
            except Exception:
                pass

        # 3. Brand detection
        brand = "unknown"
        for b in KNOWN_BRANDS:
            if re.search(rf"\b{re.escape(b.lower())}\b", text_lower):
                brand = b
                break

        # 4. Condition detection
        condition = "good"
        for cond_kw, cond_val in [
            ("brand new", "new"),
            ("cracked", "cracked"),
            ("broken", "damaged"),
            ("dented", "dented"),
            ("scratched", "scratched"),
            ("scuffed", "scratched"),
            ("worn", "worn"),
            ("new", "new"),
        ]:
            if cond_kw in text_lower:
                condition = cond_val
                break

        # 5. Distinguishing features & private details
        clauses = [c.strip() for c in re.split(r"[.;,]|\bwith\b|\bcontaining\b", description) if c.strip()]
        private_markers = (
            "serial", "s/n", "sticker", "scratch", "dent", "lock", "wallpaper",
            "inside", "card", "cash", "tag", "keychain", "engraved", "initial",
            "sleeve", "cap", "lid", "pin", "code", "name", "number", "crack",
        )
        distinguishing: list[str] = []
        private_details: list[str] = []

        for clause in clauses:
            cl = clause.lower()
            if len(clause) < 4:
                continue
            if any(m in cl for m in private_markers):
                private_details.append(clause)
            elif clause.lower() != description.lower():
                distinguishing.append(clause)

        if not private_details:
            # Ensure we still capture specific descriptors as private verification hooks
            tokens = [c for c in clauses if len(c) >= 5]
            if len(tokens) > 1:
                private_details = tokens[1:3]
            else:
                private_details = [description.strip()]

        if not distinguishing:
            distinguishing = [f"{color} {category.lower()}".strip()]

        summary_parts = [p for p in [color if color != "unknown" else "", brand if brand != "unknown" else "", category] if p]
        normalized_summary = f"{' '.join(summary_parts)}: {description[:140]}".strip()

        confidence = 0.72
        if category != "Other":
            confidence += 0.10
        if color != "unknown":
            confidence += 0.08
        if brand != "unknown":
            confidence += 0.06

        extraction = IntakeExtraction(
            category=category,
            color=color,
            brand=brand,
            condition=condition,
            distinguishing_features=distinguishing[:5],
            private_details=private_details[:5],
            normalized_summary=normalized_summary,
            extraction_confidence=round(min(0.98, confidence), 2),
        )
        return extraction, "mock"

    def embed_text(self, text: str) -> tuple[list[float] | None, str]:
        # In MOCK mode, MatcherAgent uses deterministic TF/Jaccard similarity directly
        return None, "mock"

    def compare_images(
        self,
        lost_img_bytes: bytes | None,
        found_img_bytes: bytes | None,
        lost_meta: dict[str, Any],
        found_meta: dict[str, Any],
    ) -> tuple[ImageComparisonResult, str]:
        matching: list[str] = []
        differing: list[str] = []

        hist_sim = 0.0
        hash_sim = 0.0
        used_pixels = False

        if lost_img_bytes and found_img_bytes:
            try:
                f_lost = extract_image_features_from_bytes(lost_img_bytes)
                f_found = extract_image_features_from_bytes(found_img_bytes)
                hist_sim = histogram_similarity(f_lost["histogram"], f_found["histogram"])
                hash_sim = phash_similarity(f_lost["phash"], f_found["phash"])
                used_pixels = True
            except Exception:
                used_pixels = False

        lost_cat = str(lost_meta.get("category", "Other"))
        found_cat = str(found_meta.get("category", "Other"))
        lost_col = str(lost_meta.get("color", "unknown")).lower()
        found_col = str(found_meta.get("color", "unknown")).lower()
        lost_brand = str(lost_meta.get("brand", "unknown")).lower()
        found_brand = str(found_meta.get("brand", "unknown")).lower()

        attr_score = 0.0
        if lost_cat == found_cat and lost_cat != "Other":
            attr_score += 0.40
            matching.append(f"Same category ({found_cat})")
        elif lost_cat != found_cat:
            differing.append(f"Different category ({lost_cat} vs {found_cat})")

        if lost_col != "unknown" and found_col != "unknown":
            if lost_col == found_col:
                attr_score += 0.35
                matching.append(f"Matching color ({found_col})")
            else:
                differing.append(f"Color mismatch ({lost_col} vs {found_col})")

        if lost_brand != "unknown" and found_brand != "unknown":
            if lost_brand == found_brand:
                attr_score += 0.25
                matching.append(f"Same brand ({found_meta.get('brand')})")
            else:
                differing.append(f"Brand mismatch ({lost_meta.get('brand')} vs {found_meta.get('brand')})")

        if used_pixels:
            pixel_score = 0.65 * hist_sim + 0.35 * hash_sim
            if hist_sim >= 0.75:
                matching.append(f"Strong color distribution match ({int(hist_sim * 100)}%)")
            elif hist_sim < 0.45:
                differing.append("Different color distribution in photos")
            if hash_sim >= 0.70:
                matching.append("Consistent visual silhouette")
            confidence = round(min(1.0, max(0.0, 0.55 * pixel_score + 0.45 * attr_score)), 3)
        else:
            confidence = round(min(1.0, max(0.0, attr_score)), 3)

        if confidence >= 0.75:
            same_object = "yes"
        elif confidence >= 0.48:
            same_object = "likely"
        else:
            same_object = "no"

        if lost_cat != found_cat:
            same_object = "no"
            confidence = min(confidence, 0.25)

        reasoning = (
            f"Visual & attribute check rated same_object='{same_object}' ({int(confidence * 100)}%): "
            + ("; ".join(matching) if matching else "limited visual overlap")
            + (f". Differences: {'; '.join(differing)}." if differing else ".")
        )

        return (
            ImageComparisonResult(
                same_object=same_object,  # type: ignore[arg-type]
                confidence=confidence,
                matching_features=matching,
                differing_features=differing,
                reasoning=reasoning,
            ),
            "mock",
        )

    def generate_verification_questions(
        self, found_item_data: dict[str, Any], lost_item_data: dict[str, Any]
    ) -> tuple[list[VerificationQuestionInternal], str]:
        rng = _seeded_rng(str(found_item_data.get("id", "")), str(lost_item_data.get("id", "")))
        category = str(found_item_data.get("category", "Other"))
        brand = str(found_item_data.get("brand", "unknown"))
        color = str(found_item_data.get("color", "unknown"))
        desc = str(found_item_data.get("description", ""))
        private_details: list[str] = [str(x) for x in found_item_data.get("private_details", [])]
        features: list[str] = [str(x) for x in found_item_data.get("distinguishing_features", [])]

        questions: list[VerificationQuestionInternal] = []

        # Q1 (MCQ): Brand or primary visual attribute — never reveal answer in prompt
        if brand and brand.lower() != "unknown":
            pool = [b for b in BRAND_DISTRACTORS.get(category, BRAND_DISTRACTORS["Other"]) if b.lower() != brand.lower()]
            rng.shuffle(pool)
            options = [brand] + pool[:3]
            rng.shuffle(options)
            questions.append(
                VerificationQuestionInternal(
                    id="q1",
                    prompt="Which brand or manufacturer name is marked on the item?",
                    question_type="mcq",
                    options=options,
                    correct_answer=brand,
                    expected_keywords=[brand.lower()],
                    is_trap=False,
                )
            )
        else:
            col_ans = color.capitalize() if color != "unknown" else "Black"
            col_pool = [c.capitalize() for c in ["black", "blue", "silver", "red", "green", "white"] if c.lower() != col_ans.lower()]
            rng.shuffle(col_pool)
            options = [col_ans] + col_pool[:3]
            rng.shuffle(options)
            questions.append(
                VerificationQuestionInternal(
                    id="q1",
                    prompt="What is the primary color of the item you lost?",
                    question_type="mcq",
                    options=options,
                    correct_answer=col_ans,
                    expected_keywords=[col_ans.lower()],
                    is_trap=False,
                )
            )

        # Q2 (Free-text): Primary private detail without hinting at the answer
        detail_1 = private_details[0] if private_details else (features[0] if features else desc)
        kw_1 = _tokenize(detail_1)
        # Remove category words from prompt expectations so claimant must supply specific detail
        prompt_2 = "Describe one specific sticker, tag, engraving, or unique mark on the item."
        dl1 = detail_1.lower()
        if any(w in dl1 for w in ("serial", "s/n", "pin", "code", "model")):
            prompt_2 = "Provide the serial identifier, model tag, or code associated with the item."
        elif any(w in dl1 for w in ("inside", "card", "cash", "contents", "pocket")):
            prompt_2 = "What personal contents or items were inside it when you lost it?"
        elif any(w in dl1 for w in ("lock", "wallpaper", "screen")):
            prompt_2 = "Describe the lock-screen wallpaper or protective case/sleeve."
        elif any(w in dl1 for w in ("keychain", "tag", "lanyard", "ribbon")):
            prompt_2 = "Describe the keychain, tag, or attachment connected to it."

        questions.append(
            VerificationQuestionInternal(
                id="q2",
                prompt=prompt_2,
                question_type="text",
                options=None,
                correct_answer=detail_1,
                expected_keywords=kw_1[:8] or _tokenize(desc)[:6],
                is_trap=False,
            )
        )

        # Q3 (Free-text): Secondary verification detail if available
        detail_2 = private_details[1] if len(private_details) > 1 else (features[0] if features else desc)
        kw_2 = _tokenize(detail_2)
        if detail_2 != detail_1 and kw_2:
            questions.append(
                VerificationQuestionInternal(
                    id="q3",
                    prompt="Share any additional distinguishing detail (e.g., wear, scratch location, cap/lid, or accessory).",
                    question_type="text",
                    options=None,
                    correct_answer=detail_2,
                    expected_keywords=kw_2[:8],
                    is_trap=False,
                )
            )

        # Q4 (Trap Question): Plausible detail that is NOT true for the found item
        full_text = f"{desc} {' '.join(private_details)} {' '.join(features)}".lower()
        if "crack" not in full_text and "shatter" not in full_text:
            trap_prompt = "Does the item have a cracked corner or shattered panel?"
            trap_opts = [
                "Yes, on the top right corner",
                "Yes, along the bottom edge",
                "Yes, minor hairline crack across the center",
                "None of these / not applicable",
            ]
        elif "neon" not in full_text and "fluorescent" not in full_text:
            trap_prompt = "Is there a bright neon green barcode sticker on the underside?"
            trap_opts = [
                "Yes, on the bottom left",
                "Yes, centered on the back",
                "Yes, partially peeled off",
                "None of these / not applicable",
            ]
        else:
            trap_prompt = "Does the item have initials 'X.Z.' engraved in gold lettering?"
            trap_opts = [
                "Yes, on the front",
                "Yes, inside the flap",
                "Yes, on the clasp",
                "None of these / not applicable",
            ]

        questions.append(
            VerificationQuestionInternal(
                id=f"q{len(questions) + 1}",
                prompt=trap_prompt,
                question_type="mcq",
                options=trap_opts,
                correct_answer="None of these / not applicable",
                expected_keywords=["none", "not applicable", "no"],
                is_trap=True,
            )
        )

        return questions, "mock"

    def generate_detective_questions(
        self,
        found_img_bytes: bytes | None,
        found_meta: dict[str, Any],
        lost_meta: dict[str, Any],
    ) -> tuple[list[VerificationQuestionInternal], str]:
        dom_color = str(found_meta.get("color", "unknown")).lower()
        if found_img_bytes:
            try:
                feats = extract_image_features_from_bytes(found_img_bytes)
                if feats.get("dominant_color") and feats["dominant_color"] != "unknown":
                    dom_color = str(feats["dominant_color"]).lower()
            except Exception:
                pass
        if dom_color == "unknown":
            dom_color = "black"

        rng = _seeded_rng("detective", str(found_meta.get("id", "")), str(lost_meta.get("id", "")), dom_color)
        category = str(found_meta.get("category", "Other"))
        desc = str(found_meta.get("description", ""))
        private_details: list[str] = [str(x) for x in found_meta.get("private_details", [])]
        features: list[str] = [str(x) for x in found_meta.get("distinguishing_features", [])]

        questions: list[VerificationQuestionInternal] = []

        # Detective Q1 (MCQ): Photo dominant color / exterior finish without revealing answer
        color_ans = dom_color.capitalize()
        color_pool = [
            c.capitalize()
            for c in ["black", "blue", "silver", "red", "green", "brown", "yellow", "white"]
            if c != dom_color
        ]
        rng.shuffle(color_pool)
        color_opts = [color_ans] + color_pool[:3]
        rng.shuffle(color_opts)
        questions.append(
            VerificationQuestionInternal(
                id="dq1",
                prompt=f"Looking closely at the {category.lower()} exterior, what is the primary visible body color?",
                question_type="mcq",
                options=color_opts,
                correct_answer=color_ans,
                expected_keywords=[dom_color],
                is_trap=False,
                source="detective",
            )
        )

        # Detective Q2 (Free-text): Visual mark/sticker/accessory detail from found item without hinting answer
        detail_src = private_details[0] if private_details else (features[0] if features else desc)
        kw_vis = _tokenize(detail_src)[:8] or _tokenize(desc)[:6]
        dl = detail_src.lower()
        if any(w in dl for w in ("sticker", "decal", "logo")):
            vis_prompt = "What visual sticker or decal is visible on the item, and where is it placed?"
        elif any(w in dl for w in ("tag", "keychain", "strap", "handle", "sleeve", "case")):
            vis_prompt = "Describe the color or style of any attached tag, strap, handle, or protective sleeve."
        elif any(w in dl for w in ("dent", "scratch", "scuff", "mark")):
            vis_prompt = "Which area or corner shows a visible dent, scuff, or surface mark?"
        else:
            vis_prompt = "Name one distinct visual detail on the item's surface or attachments visible in person."

        questions.append(
            VerificationQuestionInternal(
                id="dq2",
                prompt=vis_prompt,
                question_type="text",
                options=None,
                correct_answer=detail_src,
                expected_keywords=kw_vis,
                is_trap=False,
                source="detective",
            )
        )

        # Detective Q3 (Trap Question): Plausible visual detail NOT present on the found item
        full_text = f"{desc} {' '.join(private_details)} {' '.join(features)}".lower()
        if "bright orange" not in full_text and "orange" not in dom_color:
            trap_prompt = "Is there a bright orange reflective stripe wrapped around the top corner?"
            trap_opts = [
                "Yes, wrapped around the top-left corner",
                "Yes, across the front face",
                "Yes, along the bottom edge",
                "None of these / not applicable",
            ]
        else:
            trap_prompt = "Does the item have a purple star-shaped enamel pin attached to the side?"
            trap_opts = [
                "Yes, on the left side",
                "Yes, near the zipper",
                "Yes, on the back",
                "None of these / not applicable",
            ]

        questions.append(
            VerificationQuestionInternal(
                id="dq_trap",
                prompt=trap_prompt,
                question_type="mcq",
                options=trap_opts,
                correct_answer="None of these / not applicable",
                expected_keywords=["none", "not applicable", "no"],
                is_trap=True,
                source="detective",
            )
        )

        return questions, "mock"

    def grade_verification(
        self,
        questions: list[dict[str, Any]],
        user_answers: list[dict[str, str]],
        found_item_data: dict[str, Any],
    ) -> tuple[VerificationGradeResult, str]:
        ans_map = {str(a.get("question_id")): str(a.get("answer", "")).strip() for a in user_answers}
        red_flags: list[str] = []
        non_trap_scores: list[float] = []
        trap_failed = False

        for q in questions:
            qid = str(q.get("id"))
            user_ans = ans_map.get(qid, "")
            is_trap = bool(q.get("is_trap", False))
            qtype = q.get("question_type", "text")
            correct = str(q.get("correct_answer", ""))

            if is_trap:
                u_low = user_ans.lower()
                if "none" in u_low or "not applicable" in u_low or u_low in ("no", "n/a", "neither"):
                    continue
                trap_failed = True
                red_flags.append("Claimant affirmed a non-existent trap detail.")
                continue

            if qtype == "mcq":
                if user_ans.strip().lower() == correct.strip().lower():
                    non_trap_scores.append(100.0)
                else:
                    non_trap_scores.append(0.0)
            else:
                expected_kws = [str(k).lower() for k in q.get("expected_keywords", []) if str(k)]
                user_tokens = set(_tokenize(user_ans))
                if not expected_kws:
                    non_trap_scores.append(100.0 if user_tokens else 0.0)
                    continue

                # Check exact or stem/substring overlap (lenient on wording, strict on numbers/facts)
                numeric_expected = [k for k in expected_kws if any(ch.isdigit() for ch in k)]
                hits = 0
                for ek in expected_kws:
                    if ek in user_tokens or any(ek in ut or ut in ek for ut in user_tokens if len(ut) >= 3):
                        hits += 1

                numeric_ok = True
                if numeric_expected:
                    numeric_ok = any(nk in user_ans.lower() for nk in numeric_expected)

                ratio = hits / max(1, min(len(expected_kws), 3))
                if not numeric_ok:
                    ratio *= 0.4
                non_trap_scores.append(min(100.0, ratio * 100.0))

        avg_score = round(sum(non_trap_scores) / max(1, len(non_trap_scores)), 2)

        if trap_failed and avg_score < 60.0:
            risk_level = "high"
            passed = False
        elif trap_failed:
            risk_level = "medium"
            passed = False
        elif avg_score < 40.0:
            risk_level = "medium"
            passed = False
        else:
            risk_level = "low"
            passed = avg_score >= VERIFICATION_PASS_SCORE

        if passed:
            feedback = "Ownership verified! Private item details and handover instructions are now unlocked."
        elif risk_level == "high":
            feedback = "Verification flagged for Security review due to inconsistent ownership details."
        else:
            feedback = "Answers did not sufficiently match the found item's private details. Please try again carefully."

        return (
            VerificationGradeResult(
                score=avg_score,
                passed=passed,
                red_flags=red_flags,
                risk_level=risk_level,  # type: ignore[arg-type]
                feedback=feedback,
            ),
            "mock",
        )

    def parse_search_query(self, query: str) -> tuple[ParsedSearchFilters, str]:
        q_low = query.lower()
        found_type: str | None = None
        if re.search(r"\blost\b", q_low):
            found_type = "lost"
        elif re.search(r"\bfound\b", q_low):
            found_type = "found"

        found_color: str | None = None
        for c in COLOR_KEYWORDS:
            if re.search(rf"\b{re.escape(c)}\b", q_low):
                found_color = COLOR_NORMALIZATION.get(c, c)
                break

        found_brand: str | None = None
        for b in KNOWN_BRANDS:
            if re.search(rf"\b{re.escape(b.lower())}\b", q_low):
                found_brand = b
                break

        found_category: str | None = None
        for cat, kws in CATEGORY_KEYWORDS.items():
            if any(re.search(rf"\b{re.escape(kw)}\b", q_low) for kw in kws) or cat.lower() in q_low:
                found_category = cat
                break

        found_location: str | None = None
        for loc in CAMPUS_LOCATIONS:
            if loc.lower() in q_low:
                found_location = loc
                break
        if not found_location:
            if "canteen" in q_low or "cafeteria" in q_low:
                found_location = "Main Canteen"
            elif "cs" in q_low or "computer" in q_low:
                found_location = "CS Building"
            elif "admin" in q_low:
                found_location = "Admin Block"
            elif "sports" in q_low or "gym" in q_low:
                found_location = "Sports Complex"
            elif "parking" in q_low:
                found_location = "Parking Lot"

        now = datetime.now(timezone.utc).replace(tzinfo=None)
        time_from: str | None = None
        time_to: str | None = None
        if "last night" in q_low:
            yest = (now - timedelta(days=1)).replace(hour=18, minute=0, second=0, microsecond=0)
            time_from = yest.isoformat()
            time_to = now.replace(hour=6, minute=0, second=0, microsecond=0).isoformat()
        elif "yesterday" in q_low:
            yest_start = (now - timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
            yest_end = (now - timedelta(days=1)).replace(hour=23, minute=59, second=59, microsecond=0)
            time_from = yest_start.isoformat()
            time_to = yest_end.isoformat()
        elif "this morning" in q_low:
            time_from = now.replace(hour=5, minute=0, second=0, microsecond=0).isoformat()
            time_to = now.replace(hour=12, minute=0, second=0, microsecond=0).isoformat()
        elif "today" in q_low:
            time_from = now.replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
            time_to = now.isoformat()

        remove_terms = {
            "near", "at", "in", "by", "last", "night", "yesterday", "today", "this", "morning",
            "lost", "found", "the", "a", "an",
        }
        if found_color:
            remove_terms.add(found_color.lower())
        if found_brand:
            remove_terms.add(found_brand.lower())
        if found_location:
            remove_terms.update(found_location.lower().split())

        keywords = [t for t in _tokenize(query) if t not in remove_terms]

        return (
            ParsedSearchFilters(
                category=found_category,
                color=found_color,
                brand=found_brand,
                location=found_location,
                time_from=time_from,
                time_to=time_to,
                type=found_type,  # type: ignore[arg-type]
                keywords=keywords,
            ),
            "mock",
        )

    def generate_hotspot_insight(self, hotspot_summary: dict[str, Any]) -> tuple[str, str]:
        top_loc = hotspot_summary.get("top_location") or "Library"
        top_cat = hotspot_summary.get("top_category") or "Electronics"
        peak_hour = hotspot_summary.get("peak_hour")
        if peak_hour is not None:
            end_hour = (int(peak_hour) + 2) % 24
            return (
                f"Most {top_cat.lower()} reports cluster around {top_loc} between {int(peak_hour):02d}:00 and {end_hour:02d}:00.",
                "mock",
            )
        return (
            f"Highest loss activity is concentrated near {top_loc}, led by {top_cat.lower()} reports.",
            "mock",
        )
