"""Summary generation engine for the Global Issue Scanner.

Uses Claude API to produce bilingual summaries (Korean + English) and
structured key facts for each article.
"""

from __future__ import annotations

import json
from typing import Any, TypedDict

import anthropic

from src.utils.logger import get_logger

logger = get_logger(__name__)


class ArticleSummary(TypedDict):
    summary_ko: str
    summary_en: str
    key_facts: list[str]


SUMMARIZE_SYSTEM_PROMPT = """\
You are a professional multilingual news analyst. Given a news article, produce a structured summary.

Respond ONLY with valid JSON (no markdown fences):
{
  "summary_ko": "<Korean summary, 2-3 concise sentences>",
  "summary_en": "<English summary, 2-3 concise sentences>",
  "key_facts": ["<fact 1>", "<fact 2>", "..."]
}

Rules:
- Korean summary must be natural, professional Korean.
- English summary must be concise and factual.
- Key facts: 3-6 verifiable facts. No opinions or speculation.
"""

SUMMARIZE_USER_TEMPLATE = "Title: {title}\nSource: {source}\n\nContent:\n{content}"


class Summarizer:
    """Generate bilingual summaries and key facts for articles."""

    def __init__(self) -> None:
        self._client: anthropic.Anthropic | None = None
        self._model = "claude-sonnet-4-6"

    def summarize(self, title: str, content: str, source: str = "") -> ArticleSummary:
        """Generate a structured summary for a single article."""
        last_error: Exception | None = None
        for attempt in range(1, 4):
            try:
                return self._call_api(title, content, source)
            except Exception as exc:
                last_error = exc
                logger.warning(
                    "Summarization attempt %d/3 failed for '%s': %s",
                    attempt, title[:60], exc,
                )
        raise RuntimeError(f"Failed to summarize '{title[:80]}' after 3 attempts: {last_error}")

    @property
    def client(self) -> anthropic.Anthropic:
        if self._client is None:
            self._client = anthropic.Anthropic()
        return self._client

    def _call_api(self, title: str, content: str, source: str) -> ArticleSummary:
        content_text = content[:5000] if content else ""
        user_message = SUMMARIZE_USER_TEMPLATE.format(
            title=title, source=source, content=content_text,
        )
        response = self.client.messages.create(
            model=self._model, max_tokens=1024,
            system=SUMMARIZE_SYSTEM_PROMPT,
            messages=[{"role": "user", "content": user_message}],
        )
        raw_text = response.content[0].text.strip()
        return self._parse_response(raw_text)

    @staticmethod
    def _parse_response(raw: str) -> ArticleSummary:
        data: dict[str, Any] = json.loads(raw)
        summary_ko = str(data.get("summary_ko", ""))
        summary_en = str(data.get("summary_en", ""))
        key_facts_raw = data.get("key_facts", [])
        if not isinstance(key_facts_raw, list):
            key_facts_raw = [str(key_facts_raw)]
        key_facts = [str(f) for f in key_facts_raw if f]

        if not summary_ko or not summary_en:
            raise ValueError("Missing required summary fields")

        return ArticleSummary(summary_ko=summary_ko, summary_en=summary_en, key_facts=key_facts)
