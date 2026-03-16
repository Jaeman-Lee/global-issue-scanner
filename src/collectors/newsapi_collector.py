"""NewsAPI collector for the Global Issue Scanner.

Fetches articles from the NewsAPI top-headlines and everything endpoints.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from newsapi import NewsApiClient
from newsapi.newsapi_exception import NewsAPIException as NewsApiException

from src.collectors.base import BaseCollector, RawArticle
from src.utils.config import get_settings, get_api_key
from src.utils.logger import get_logger

logger = get_logger(__name__)

_PAGE_SIZE = 50


def _parse_datetime(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None


class NewsAPICollector(BaseCollector):
    """Collect articles via the NewsAPI service."""

    def __init__(self) -> None:
        settings = get_settings()
        newsapi_cfg = getattr(settings, "newsapi", {})
        try:
            api_key = get_api_key("NEWSAPI_KEY")
        except EnvironmentError:
            api_key = ""
            logger.warning("NEWSAPI_KEY not set; collector will be non-functional")

        self._client = NewsApiClient(api_key=api_key)
        self._page_size = newsapi_cfg.get("page_size", _PAGE_SIZE)
        self._seen_urls: set[str] = set()

        # Gather keywords from themes config for the 'everything' endpoint
        themes_cfg = getattr(settings, "themes", {})
        self._keywords: list[str] = []
        for theme_data in themes_cfg.values():
            if isinstance(theme_data, dict):
                kws = theme_data.get("keywords", [])
                self._keywords.extend(kws[:3])  # top 3 per theme

        logger.info("NewsAPICollector initialised (%d keywords)", len(self._keywords))

    def collect(self) -> list[RawArticle]:
        articles: list[RawArticle] = []
        articles.extend(self._fetch_top_headlines())
        articles.extend(self._fetch_everything())
        logger.info("NewsAPICollector finished: %d article(s)", len(articles))
        return articles

    def _fetch_top_headlines(self) -> list[RawArticle]:
        results: list[RawArticle] = []
        for lang in ("en",):
            try:
                response = self._client.get_top_headlines(
                    language=lang, page_size=self._page_size
                )
                results.extend(self._parse_response(response))
            except NewsApiException as exc:
                logger.error("NewsAPI top-headlines error: %s", exc)
            except Exception as exc:
                logger.error("Unexpected error in top-headlines: %s", exc)
        return results

    def _fetch_everything(self) -> list[RawArticle]:
        if not self._keywords:
            return []
        results: list[RawArticle] = []
        for keyword in self._keywords[:10]:  # limit to avoid rate limits
            try:
                response = self._client.get_everything(
                    q=keyword, language="en", sort_by="publishedAt",
                    page_size=self._page_size
                )
                results.extend(self._parse_response(response))
            except NewsApiException as exc:
                logger.error("NewsAPI everything error for '%s': %s", keyword, exc)
            except Exception as exc:
                logger.error("Unexpected error for '%s': %s", keyword, exc)
        return results

    def _parse_response(self, response: dict[str, Any]) -> list[RawArticle]:
        if response.get("status") != "ok":
            return []
        results: list[RawArticle] = []
        for item in response.get("articles", []):
            article = self._convert_article(item)
            if article:
                results.append(article)
        return results

    def _convert_article(self, item: dict[str, Any]) -> RawArticle | None:
        url = item.get("url", "")
        if not url or url in self._seen_urls:
            return None
        self._seen_urls.add(url)

        title = (item.get("title") or "").strip()
        description = (item.get("description") or "").strip()
        body = (item.get("content") or "").strip()
        content = body if body else description
        if not content and not title:
            return None

        source_info = item.get("source") or {}
        source_name = source_info.get("name", "NewsAPI")

        return RawArticle(
            title=title,
            url=url,
            source=source_name,
            content=content,
            published_at=_parse_datetime(item.get("publishedAt")),
            author=item.get("author"),
            language="en",
            extra_meta={"image_url": item.get("urlToImage")},
        )
