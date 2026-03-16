"""RSS feed collector for the Global Issue Scanner.

Parses configured RSS feeds using feedparser and optionally enriches
truncated entries with full-text extraction via newspaper4k.
"""

from __future__ import annotations

import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any

import feedparser

from src.collectors.base import BaseCollector, RawArticle
from src.utils.config import get_settings
from src.utils.logger import get_logger

logger = get_logger(__name__)

_MIN_CONTENT_LENGTH = 200


def _extract_full_text(url: str) -> str | None:
    """Use newspaper4k to download and parse the full article text."""
    try:
        from newspaper import Article
        article = Article(url)
        article.download()
        article.parse()
        text = (article.text or "").strip()
        return text if text else None
    except Exception as exc:
        logger.debug("newspaper extraction failed for %s: %s", url, exc)
        return None


def _parse_published(entry: Any) -> datetime | None:
    """Best-effort extraction of the publication date from a feed entry."""
    for attr in ("published", "updated"):
        raw = getattr(entry, attr, None) or entry.get(attr)
        if raw:
            try:
                return parsedate_to_datetime(raw)
            except Exception:
                pass
    return None


def _entry_content(entry: Any) -> str:
    """Return the best available content string from an RSS entry."""
    if hasattr(entry, "content") and entry.content:
        for block in entry.content:
            value = getattr(block, "value", None) or block.get("value", "")
            if value:
                return value.strip()
    for attr in ("summary", "description"):
        text = getattr(entry, attr, None) or entry.get(attr)
        if text:
            return text.strip()
    return ""


class RSSCollector(BaseCollector):
    """Collect articles from a configured list of RSS / Atom feeds."""

    def __init__(self) -> None:
        settings = get_settings()
        feeds_cfg = getattr(settings, "rss_feeds", [])
        self._feeds: list[dict[str, Any]] = feeds_cfg if isinstance(feeds_cfg, list) else []
        self._last_fetch: dict[str, float] = {}
        self._seen_urls: set[str] = set()
        logger.info("RSSCollector initialised with %d feed(s)", len(self._feeds))

    def collect(self) -> list[RawArticle]:
        """Fetch all configured RSS feeds and return new articles."""
        articles: list[RawArticle] = []
        for feed_cfg in self._feeds:
            url = feed_cfg if isinstance(feed_cfg, str) else feed_cfg.get("url", "")
            name = feed_cfg.get("name", "RSS") if isinstance(feed_cfg, dict) else "RSS"
            lang = feed_cfg.get("language", "en") if isinstance(feed_cfg, dict) else "en"
            if not url:
                continue
            try:
                new_articles = self._fetch_feed(url, name, lang)
                articles.extend(new_articles)
            except Exception as exc:
                logger.error("Error fetching feed %s: %s", url, exc)
        logger.info("RSSCollector finished: %d article(s)", len(articles))
        return articles

    def _fetch_feed(self, feed_url: str, source_name: str, language: str) -> list[RawArticle]:
        """Fetch and parse a single RSS/Atom feed."""
        logger.debug("Fetching feed: %s", feed_url)
        last = self._last_fetch.get(feed_url)
        modified = time.gmtime(last) if last else None
        parsed = feedparser.parse(feed_url, modified=modified)

        status = getattr(parsed, "status", None)
        if status is not None and status >= 400:
            logger.warning("Feed %s returned HTTP %s", feed_url, status)
            return []
        if status == 304:
            return []
        if parsed.bozo and not parsed.entries:
            logger.warning("Malformed feed with no entries: %s", feed_url)
            return []

        self._last_fetch[feed_url] = time.time()
        articles: list[RawArticle] = []
        for entry in parsed.entries:
            article = self._process_entry(entry, feed_url, source_name, language)
            if article is not None:
                articles.append(article)
        return articles

    def _process_entry(
        self, entry: Any, feed_url: str, source_name: str, language: str
    ) -> RawArticle | None:
        url: str = getattr(entry, "link", None) or entry.get("link", "")
        if url in self._seen_urls:
            return None
        self._seen_urls.add(url)

        title: str = (getattr(entry, "title", None) or entry.get("title", "")).strip()
        content = _entry_content(entry)

        if len(content) < _MIN_CONTENT_LENGTH and url:
            full_text = _extract_full_text(url)
            if full_text and len(full_text) > len(content):
                content = full_text

        if not content and not title:
            return None

        author = getattr(entry, "author", None) or entry.get("author")
        published = _parse_published(entry)

        return RawArticle(
            title=title,
            url=url,
            source=source_name,
            content=content,
            published_at=published,
            author=author,
            language=language,
            extra_meta={"feed_url": feed_url},
        )
