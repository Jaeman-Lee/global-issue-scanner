"""Deduplication engine for the Global Issue Scanner.

Detects and removes duplicate articles using SHA-256 hashing for exact
matches and title similarity via difflib for near-duplicates.
"""

from __future__ import annotations

from difflib import SequenceMatcher

from src.collectors.base import RawArticle
from src.utils.logger import get_logger

logger = get_logger(__name__)

SIMILARITY_THRESHOLD = 0.85


class Deduplicator:
    """Removes duplicate articles before further processing.

    Two-phase deduplication:
      1. Exact duplicate detection via SHA-256 hash of (url + title).
      2. Near-duplicate detection via title similarity (SequenceMatcher).
    """

    def __init__(self) -> None:
        self._known_hashes: set[str] = set()

    def deduplicate(self, articles: list[RawArticle]) -> list[RawArticle]:
        """Filter a list of articles, returning only unique ones."""
        if not articles:
            return []

        unique: list[RawArticle] = []
        seen_titles: list[str] = []

        for article in articles:
            h = RawArticle.content_hash(article.title, article.url)

            # Phase 1: exact duplicate (hash match)
            if h in self._known_hashes:
                logger.debug("Exact duplicate skipped: %s", article.title[:80])
                continue

            # Phase 2: near-duplicate (title similarity)
            if self._is_similar_to_any(article.title, seen_titles):
                logger.debug("Near-duplicate skipped: %s", article.title[:80])
                continue

            self._known_hashes.add(h)
            seen_titles.append(article.title)
            unique.append(article)

        logger.info(
            "Deduplication: %d/%d articles kept", len(unique), len(articles)
        )
        return unique

    @staticmethod
    def _is_similar_to_any(title: str, existing_titles: list[str]) -> bool:
        title_lower = title.lower().strip()
        for existing in existing_titles:
            ratio = SequenceMatcher(None, title_lower, existing.lower().strip()).ratio()
            if ratio >= SIMILARITY_THRESHOLD:
                return True
        return False
