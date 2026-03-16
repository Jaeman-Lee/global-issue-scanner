"""Notion database publisher for the Global Issue Scanner.

Creates pages in theme-specific Notion databases for each processed article.
Handles API rate-limiting with exponential back-off retries.
"""

from __future__ import annotations

import time
from typing import Any

from notion_client import Client
from notion_client.errors import APIResponseError

from src.utils.logger import get_logger

logger = get_logger(__name__)

# Retry configuration for 429 (rate-limit) responses
MAX_RETRIES = 5
INITIAL_BACKOFF_SECONDS = 1.0
BACKOFF_MULTIPLIER = 2.0


class NotionPublisher:
    """Publishes processed article data as pages in Notion databases."""

    def __init__(self) -> None:
        from src.utils.config import get_settings, get_api_key
        settings = get_settings()

        token = get_api_key("NOTION_TOKEN")
        self.client = Client(auth=token)

        # Map theme slugs to their corresponding Notion database IDs.
        notion_cfg = getattr(settings, "notion", {})
        db_ids = notion_cfg.get("database_ids", {}) if isinstance(notion_cfg, dict) else {}
        # Build map: theme -> database_id (filter out empty values)
        self.database_map: dict[str, str] = {k: v for k, v in db_ids.items() if v}

    def publish(self, article_data: dict[str, Any]) -> str:
        """Create a Notion page for the given article.

        Args:
            article_data: Dictionary containing article fields such as title,
                source, url, date, theme, credibility_score, summary_kr,
                summary_en, claims, and key_facts.

        Returns:
            The Notion page ID of the newly created page.

        Raises:
            ValueError: If no database is configured for the article theme.
            APIResponseError: On unrecoverable Notion API errors.
        """
        theme = article_data.get("theme", "uncategorized")
        database_id = self.database_map.get(theme)
        if not database_id:
            raise ValueError(
                f"No Notion database configured for theme '{theme}'. "
                f"Available themes: {list(self.database_map.keys())}"
            )

        properties = self._build_properties(article_data)
        children = self._build_body_blocks(article_data)

        payload: dict[str, Any] = {
            "parent": {"database_id": database_id},
            "properties": properties,
            "children": children,
        }

        response = self._create_page_with_retry(payload)
        page_id: str = response["id"]
        logger.info(
            "Published to Notion: page_id=%s theme=%s title=%s",
            page_id,
            theme,
            article_data.get("title", ""),
        )
        return page_id

    # ------------------------------------------------------------------
    # Property / block builders
    # ------------------------------------------------------------------

    @staticmethod
    def _build_properties(data: dict[str, Any]) -> dict[str, Any]:
        """Build the Notion page properties object."""
        credibility_score = data.get("credibility_score", 0)
        claims = data.get("claims", [])
        claims_text = ""
        if claims:
            parts: list[str] = []
            for c in claims:
                if isinstance(c, dict):
                    parts.append(
                        f"[{c.get('status', 'unverified').upper()}] {c.get('text', '')}"
                    )
                else:
                    parts.append(str(c))
            claims_text = "\n".join(parts)

        return {
            "Title": {
                "title": [
                    {"text": {"content": _truncate(data.get("title", "Untitled"), 2000)}}
                ]
            },
            "Source": {
                "rich_text": [
                    {"text": {"content": _truncate(data.get("source", ""), 2000)}}
                ]
            },
            "URL": {"url": data.get("url", None)},
            "Date": {
                "date": {"start": str(data.get("date", ""))} if data.get("date") else None
            },
            "Theme": {
                "select": {"name": data.get("theme", "uncategorized")}
            },
            "Credibility Score": {"number": credibility_score},
            "Summary KR": {
                "rich_text": [
                    {
                        "text": {
                            "content": _truncate(
                                data.get("summary_kr", ""), 2000
                            )
                        }
                    }
                ]
            },
            "Summary EN": {
                "rich_text": [
                    {
                        "text": {
                            "content": _truncate(
                                data.get("summary_en", ""), 2000
                            )
                        }
                    }
                ]
            },
            "Claims": {
                "rich_text": [
                    {"text": {"content": _truncate(claims_text, 2000)}}
                ]
            },
            "Verified": {"checkbox": credibility_score >= 7},
        }

    @staticmethod
    def _build_body_blocks(data: dict[str, Any]) -> list[dict[str, Any]]:
        """Build rich-text body blocks for the Notion page content."""
        blocks: list[dict[str, Any]] = []

        # Heading: Summary (KR)
        blocks.append(_heading_block("Summary (KR)"))
        blocks.append(_paragraph_block(data.get("summary_kr", "")))

        # Heading: Summary (EN)
        blocks.append(_heading_block("Summary (EN)"))
        blocks.append(_paragraph_block(data.get("summary_en", "")))

        # Heading: Key Facts
        blocks.append(_heading_block("Key Facts"))
        for fact in data.get("key_facts", []):
            blocks.append(_bulleted_list_block(str(fact)))

        # Heading: Claims & Verification
        blocks.append(_heading_block("Claims & Verification"))
        for claim in data.get("claims", []):
            if isinstance(claim, dict):
                text = f"[{claim.get('status', 'unverified').upper()}] {claim.get('text', '')}"
            else:
                text = str(claim)
            blocks.append(_bulleted_list_block(text))

        # Heading: Source
        blocks.append(_heading_block("Source"))
        url = data.get("url", "")
        source_name = data.get("source", "Unknown")
        if url:
            blocks.append(
                {
                    "object": "block",
                    "type": "paragraph",
                    "paragraph": {
                        "rich_text": [
                            {
                                "type": "text",
                                "text": {"content": source_name, "link": {"url": url}},
                            }
                        ]
                    },
                }
            )
        else:
            blocks.append(_paragraph_block(source_name))

        return blocks

    # ------------------------------------------------------------------
    # Retry logic
    # ------------------------------------------------------------------

    def _create_page_with_retry(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Create a Notion page, retrying on 429 rate-limit responses."""
        backoff = INITIAL_BACKOFF_SECONDS
        last_error: Exception | None = None

        for attempt in range(1, MAX_RETRIES + 1):
            try:
                response: Any = self.client.pages.create(**payload)
                return response  # type: ignore[return-value]
            except APIResponseError as exc:
                last_error = exc
                if exc.status == 429:
                    retry_after = backoff
                    # Respect Retry-After header if present
                    if hasattr(exc, "headers") and exc.headers:
                        retry_header = exc.headers.get("Retry-After")
                        if retry_header is not None:
                            try:
                                retry_after = float(retry_header)
                            except (ValueError, TypeError):
                                pass
                    logger.warning(
                        "Notion rate limited (attempt %d/%d). "
                        "Retrying in %.1fs...",
                        attempt,
                        MAX_RETRIES,
                        retry_after,
                    )
                    time.sleep(retry_after)
                    backoff *= BACKOFF_MULTIPLIER
                else:
                    logger.error(
                        "Notion API error (status=%s): %s", exc.status, exc
                    )
                    raise

        # All retries exhausted
        logger.error("Notion page creation failed after %d retries", MAX_RETRIES)
        raise last_error  # type: ignore[misc]


# ------------------------------------------------------------------
# Block helper functions
# ------------------------------------------------------------------


def _heading_block(text: str) -> dict[str, Any]:
    return {
        "object": "block",
        "type": "heading_2",
        "heading_2": {
            "rich_text": [{"type": "text", "text": {"content": text}}]
        },
    }


def _paragraph_block(text: str) -> dict[str, Any]:
    return {
        "object": "block",
        "type": "paragraph",
        "paragraph": {
            "rich_text": [
                {"type": "text", "text": {"content": _truncate(text, 2000)}}
            ]
        },
    }


def _bulleted_list_block(text: str) -> dict[str, Any]:
    return {
        "object": "block",
        "type": "bulleted_list_item",
        "bulleted_list_item": {
            "rich_text": [
                {"type": "text", "text": {"content": _truncate(text, 2000)}}
            ]
        },
    }


def _truncate(text: str, max_length: int) -> str:
    """Truncate text to fit Notion's rich-text content limits."""
    if len(text) <= max_length:
        return text
    return text[: max_length - 3] + "..."
