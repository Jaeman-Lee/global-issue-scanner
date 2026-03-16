"""Theme categorization engine for the Global Issue Scanner.

Classifies articles into one of six themes using Claude AI, with a
keyword-based fallback when the API is unavailable.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

import anthropic

from src.utils.logger import get_logger

logger = get_logger(__name__)

THEMES = ("politics", "diplomacy", "finance", "tech", "security", "energy")

THEME_KEYWORDS: dict[str, list[str]] = {
    "politics": [
        "election", "president", "parliament", "vote", "legislation",
        "government", "party", "campaign", "senate", "congress",
        "minister", "opposition", "policy", "referendum", "democrat",
        "republican", "coalition", "impeach", "constitution", "political",
        "선거", "국회", "대통령", "정당",
    ],
    "diplomacy": [
        "treaty", "ambassador", "summit", "bilateral", "multilateral",
        "united nations", "nato", "diplomatic", "foreign affairs",
        "sanctions", "embassy", "diplomacy", "negotiation", "alliance",
        "ceasefire", "sovereignty", "g7", "g20", "envoy",
        "정상회담", "제재", "외교",
    ],
    "finance": [
        "market", "stock", "bond", "gdp", "inflation", "interest rate",
        "central bank", "fed", "imf", "world bank", "economy", "trade",
        "tariff", "currency", "recession", "fiscal", "monetary",
        "investment", "debt", "banking", "financial",
        "금리", "증시", "경제",
    ],
    "tech": [
        "ai", "artificial intelligence", "semiconductor", "chip", "quantum",
        "cyber", "software", "startup", "blockchain", "5g", "6g", "robot",
        "autonomous", "cloud", "data center", "big tech", "algorithm",
        "machine learning", "technology", "digital", "innovation",
        "반도체", "양자",
    ],
    "security": [
        "military", "defense", "missile", "nuclear", "weapon", "army",
        "navy", "conflict", "war", "terrorism", "intelligence", "espionage",
        "drone", "invasion", "attack", "threat", "nato", "armed forces",
        "cybersecurity", "surveillance", "security",
        "국방", "미사일",
    ],
    "energy": [
        "oil", "gas", "opec", "renewable", "solar", "wind", "nuclear energy",
        "pipeline", "energy", "carbon", "emission", "climate", "coal",
        "hydrogen", "ev", "electric vehicle", "battery", "grid", "power",
        "fossil fuel", "green",
        "기후", "에너지",
    ],
}

CLASSIFY_SYSTEM_PROMPT = """\
You are an expert news article classifier. Classify the given article into \
exactly ONE of these themes: politics, diplomacy, finance, tech, security, energy

Respond ONLY with valid JSON (no markdown fences):
{"theme": "<theme>", "confidence": <float 0.0-1.0>, "reasoning": "<one sentence>"}
"""

CLASSIFY_USER_TEMPLATE = "Title: {title}\n\nContent (truncated):\n{content}"


@dataclass
class CategoryResult:
    theme: str
    confidence: float
    reasoning: str


class Categorizer:
    """Classify articles into predefined themes."""

    def __init__(self) -> None:
        self._client: anthropic.Anthropic | None = None
        self._model = "claude-sonnet-4-6"

    def categorize(self, title: str, content: str) -> CategoryResult:
        """Categorize by title+content. Tries Claude API, falls back to keywords."""
        try:
            return self._api_classify(title, content)
        except Exception:
            logger.warning(
                "Claude API classification failed for '%s'; falling back to keywords",
                title[:80], exc_info=True,
            )
            return self.keyword_classify(title, content)

    def keyword_classify(self, title: str, content: str) -> CategoryResult:
        """Fallback classification using keyword frequency matching."""
        text = f"{title} {content}".lower()
        scores: dict[str, int] = {theme: 0 for theme in THEMES}
        for theme, keywords in THEME_KEYWORDS.items():
            for kw in keywords:
                if kw in text:
                    scores[theme] += 1

        best_theme = max(scores, key=lambda t: scores[t])
        total_hits = sum(scores.values())
        best_hits = scores[best_theme]

        if total_hits == 0:
            return CategoryResult(theme="politics", confidence=0.1, reasoning="No keyword matches; defaulting.")

        confidence = round(min(best_hits / max(total_hits, 1), 1.0), 2)
        return CategoryResult(
            theme=best_theme, confidence=confidence,
            reasoning=f"Keyword fallback: {best_hits}/{total_hits} hits for '{best_theme}'.",
        )

    @property
    def client(self) -> anthropic.Anthropic:
        if self._client is None:
            self._client = anthropic.Anthropic()
        return self._client

    def _api_classify(self, title: str, content: str) -> CategoryResult:
        content_preview = content[:3000] if content else ""
        user_message = CLASSIFY_USER_TEMPLATE.format(title=title, content=content_preview)

        response = self.client.messages.create(
            model=self._model, max_tokens=256,
            system=CLASSIFY_SYSTEM_PROMPT,
            messages=[{"role": "user", "content": user_message}],
        )
        raw_text = response.content[0].text.strip()
        return self._parse_response(raw_text)

    @staticmethod
    def _parse_response(raw: str) -> CategoryResult:
        data: dict[str, Any] = json.loads(raw)
        theme = data.get("theme", "").lower().strip()
        if theme not in THEMES:
            raise ValueError(f"Invalid theme '{theme}'")
        confidence = max(0.0, min(float(data.get("confidence", 0.5)), 1.0))
        reasoning = str(data.get("reasoning", ""))
        return CategoryResult(theme=theme, confidence=round(confidence, 2), reasoning=reasoning)
