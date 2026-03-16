"""Twitter/X collector for the Global Issue Scanner.

Uses the Tweepy v2 Client to fetch tweets from configured user
timelines and hashtag searches.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import tweepy

from src.collectors.base import BaseCollector, RawArticle
from src.utils.config import get_settings, get_api_key
from src.utils.logger import get_logger

logger = get_logger(__name__)

_TWEET_FIELDS = ["id", "text", "created_at", "author_id", "public_metrics", "entities", "lang"]
_USER_FIELDS = ["id", "username", "name"]
_MAX_RESULTS = 100


def _tweet_url(username: str | None, tweet_id: str | int) -> str:
    handle = username or "i"
    return f"https://x.com/{handle}/status/{tweet_id}"


def _extract_urls(tweet: tweepy.Tweet) -> list[str]:
    entities: dict[str, Any] = getattr(tweet, "entities", None) or {}
    urls: list[str] = []
    for url_obj in entities.get("urls", []):
        expanded = url_obj.get("expanded_url") or url_obj.get("url")
        if expanded:
            urls.append(expanded)
    return urls


class TwitterCollector(BaseCollector):
    """Collect tweets from configured accounts and hashtag searches."""

    def __init__(self) -> None:
        settings = get_settings()
        twitter_cfg = getattr(settings, "twitter", {})

        try:
            bearer_token = get_api_key("TWITTER_BEARER_TOKEN")
        except EnvironmentError:
            bearer_token = ""
            logger.warning("TWITTER_BEARER_TOKEN not set; collector will be non-functional")

        self._client = tweepy.Client(
            bearer_token=bearer_token or None,
            wait_on_rate_limit=True,
        )
        self._accounts: list[str] = twitter_cfg.get("accounts", [])
        self._hashtags: list[str] = twitter_cfg.get("hashtags", [])
        self._seen_ids: set[str] = set()
        self._user_cache: dict[str, str] = {}

        logger.info(
            "TwitterCollector initialised (%d account(s), %d hashtag(s))",
            len(self._accounts), len(self._hashtags),
        )

    def collect(self) -> list[RawArticle]:
        articles: list[RawArticle] = []
        articles.extend(self._fetch_user_timelines())
        articles.extend(self._fetch_hashtag_searches())
        logger.info("TwitterCollector finished: %d article(s)", len(articles))
        return articles

    def _fetch_user_timelines(self) -> list[RawArticle]:
        results: list[RawArticle] = []
        for username in self._accounts:
            try:
                user_id = self._resolve_user_id(username)
                if user_id is None:
                    continue
                results.extend(self._fetch_timeline(user_id, username))
            except Exception as exc:
                logger.error("Error fetching timeline for @%s: %s", username, exc)
        return results

    def _resolve_user_id(self, username: str) -> str | None:
        for uid, uname in self._user_cache.items():
            if uname.lower() == username.lower():
                return uid
        try:
            response = self._client.get_user(username=username, user_fields=_USER_FIELDS)
        except tweepy.TweepyException as exc:
            logger.error("Failed to resolve @%s: %s", username, exc)
            return None
        if response.data is None:
            logger.warning("Twitter user @%s not found", username)
            return None
        user_id = str(response.data.id)
        self._user_cache[user_id] = response.data.username
        return user_id

    def _fetch_timeline(self, user_id: str, username: str) -> list[RawArticle]:
        try:
            response = self._client.get_users_tweets(
                id=user_id, max_results=_MAX_RESULTS,
                tweet_fields=_TWEET_FIELDS, user_fields=_USER_FIELDS,
            )
        except tweepy.TooManyRequests:
            logger.warning("Rate limit for @%s timeline; skipping", username)
            return []
        except tweepy.TweepyException as exc:
            logger.error("Error fetching timeline for @%s: %s", username, exc)
            return []

        if not response.data:
            return []
        return [a for tweet in response.data if (a := self._convert_tweet(tweet, username)) is not None]

    def _fetch_hashtag_searches(self) -> list[RawArticle]:
        results: list[RawArticle] = []
        for tag in self._hashtags:
            query = f"{tag} -is:retweet"
            try:
                results.extend(self._search_tweets(query))
            except Exception as exc:
                logger.error("Error searching '%s': %s", tag, exc)
        return results

    def _search_tweets(self, query: str) -> list[RawArticle]:
        try:
            response = self._client.search_recent_tweets(
                query=query, max_results=_MAX_RESULTS,
                tweet_fields=_TWEET_FIELDS, user_fields=_USER_FIELDS,
                expansions=["author_id"],
            )
        except tweepy.TooManyRequests:
            logger.warning("Rate limit searching '%s'; skipping", query)
            return []
        except tweepy.TweepyException as exc:
            logger.error("Error searching '%s': %s", query, exc)
            return []

        if not response.data:
            return []

        if response.includes and "users" in response.includes:
            for user in response.includes["users"]:
                self._user_cache[str(user.id)] = user.username

        return [a for tweet in response.data if (a := self._convert_tweet(tweet)) is not None]

    def _convert_tweet(self, tweet: tweepy.Tweet, fallback_username: str | None = None) -> RawArticle | None:
        tid = str(tweet.id)
        if tid in self._seen_ids:
            return None
        self._seen_ids.add(tid)

        text = (tweet.text or "").strip()
        if not text:
            return None

        author_id = str(tweet.author_id) if tweet.author_id else None
        username = self._user_cache.get(author_id, fallback_username) if author_id else fallback_username
        metrics = getattr(tweet, "public_metrics", None) or {}
        urls = _extract_urls(tweet)

        created_at = None
        if tweet.created_at is not None:
            created_at = tweet.created_at if tweet.created_at.tzinfo else tweet.created_at.replace(tzinfo=timezone.utc)

        return RawArticle(
            title=text[:100] if text else "",
            url=_tweet_url(username, tweet.id),
            source=f"Twitter/@{username}" if username else "Twitter",
            content=text,
            published_at=created_at,
            author=username,
            language=getattr(tweet, "lang", "en") or "en",
            extra_meta={
                "tweet_id": tid,
                "metrics": dict(metrics),
                "urls": urls,
            },
        )
