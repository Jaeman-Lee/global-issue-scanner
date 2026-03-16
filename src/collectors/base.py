"""Base collector interface and common data structures.

Every data-source collector inherits from :class:`BaseCollector` and
returns a list of :class:`RawArticle` dataclass instances.
"""

from __future__ import annotations

import hashlib
from abc import ABC, abstractmethod
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from typing import Any, Optional


@dataclass
class RawArticle:
    """Container for an article as ingested from a source.

    Attributes
    ----------
    title : str
        Headline / title of the article.
    url : str
        Canonical URL.
    source : str
        Human-readable source name (e.g. ``"Reuters"``, ``"rss"``, ``"twitter"``).
    content : str
        Full or partial article body.
    published_at : datetime | None
        Publication timestamp.
    author : str | None
        Author byline if available.
    language : str
        ISO 639-1 language code.  Defaults to ``"en"``.
    extra_meta : dict[str, Any]
        Arbitrary additional metadata from the source.
    """

    title: str
    url: str
    source: str
    content: str = ""
    published_at: Optional[datetime] = None
    author: Optional[str] = None
    language: str = "en"
    extra_meta: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Serialise to a plain dictionary."""
        d = asdict(self)
        if self.published_at:
            d["published_at"] = self.published_at.isoformat()
        return d

    @staticmethod
    def content_hash(title: str, url: str) -> str:
        """Compute a SHA-256 deduplication hash for an article."""
        raw = f"{url.strip()}|{title.strip().lower()}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class BaseCollector(ABC):
    """Abstract base class for all data-source collectors.

    Sub-classes must implement :meth:`collect`, which performs the
    actual retrieval and returns a list of :class:`RawArticle` objects.
    """

    @abstractmethod
    def collect(self) -> list[RawArticle]:
        """Fetch articles from the data source."""
        ...

    def __repr__(self) -> str:
        return f"<{self.__class__.__name__}>"
