#!/usr/bin/env python3
"""Pipeline orchestrator for the Global Issue Scanner.

Executes a 5-stage pipeline:
    COLLECT -> DEDUP -> CATEGORIZE+SUMMARIZE -> VERIFY -> PUBLISH
"""

from __future__ import annotations

import argparse
import os
import sys
import traceback
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from src.utils.config import get_settings
from src.utils.logger import get_logger
from src.database.schema import init_db
from src.database import operations as db_ops

from src.collectors.base import RawArticle
from src.collectors.rss_collector import RSSCollector
from src.collectors.newsapi_collector import NewsAPICollector
from src.collectors.twitter_collector import TwitterCollector
from src.processors.deduplicator import Deduplicator
from src.processors.categorizer import Categorizer
from src.processors.summarizer import Summarizer
from src.verifiers.credibility import CredibilityVerifier
from src.publishers.markdown_publisher import MarkdownPublisher
from src.publishers.notion_publisher import NotionPublisher

logger = get_logger(__name__)

COLLECTOR_REGISTRY: dict[str, type] = {
    "rss": RSSCollector,
    "newsapi": NewsAPICollector,
    "twitter": TwitterCollector,
}


@dataclass
class RunStats:
    collected: int = 0
    after_dedup: int = 0
    categorized: int = 0
    verified: int = 0
    published: int = 0
    errors: list[str] = field(default_factory=list)

    def summary(self) -> str:
        lines = [
            "=" * 60, "Pipeline Run Summary", "=" * 60,
            f"  Collected:       {self.collected}",
            f"  After dedup:     {self.after_dedup}",
            f"  Categorized:     {self.categorized}",
            f"  Verified:        {self.verified}",
            f"  Published:       {self.published}",
            f"  Errors:          {len(self.errors)}",
        ]
        if self.errors:
            lines.append("  Error details:")
            for err in self.errors[:10]:
                lines.append(f"    - {err}")
        lines.append("=" * 60)
        return "\n".join(lines)


class Pipeline:
    """Main orchestrator for the Global Issue Scanner."""

    def __init__(
        self, *, dry_run: bool = False, theme: str | None = None,
        limit: int | None = None, skip_verify: bool = False,
        sources: list[str] | None = None,
    ) -> None:
        self.dry_run = dry_run
        self.theme = theme
        self.limit = limit
        self.skip_verify = skip_verify
        self.sources = sources or list(COLLECTOR_REGISTRY.keys())
        self.stats = RunStats()
        self._published_articles: list[dict[str, Any]] = []

        # Init DB
        settings = get_settings()
        db_path = getattr(settings, "database", {}).get("path", "data/global_issues.db")
        self.conn = init_db(db_path)

        # Processors
        self.deduplicator = Deduplicator()
        self.categorizer = Categorizer()
        self.summarizer = Summarizer()
        self.verifier = CredibilityVerifier()

        # Publishers
        self.md_publisher = MarkdownPublisher()
        self.notion_publisher: NotionPublisher | None = None
        if not self.dry_run:
            try:
                self.notion_publisher = NotionPublisher()
            except Exception:
                logger.warning("NotionPublisher unavailable; Markdown only.")

    def run(self) -> RunStats:
        """Execute the full pipeline and return run statistics."""
        run_start = datetime.now(timezone.utc)
        run_id: int | None = None

        try:
            run_id = db_ops.start_run(self.conn)

            # Stage 1: COLLECT
            articles = self._stage_collect()

            # Stage 2: DEDUP
            articles = self._stage_dedup(articles)

            # Stage 3: CATEGORIZE + SUMMARIZE
            processed = self._stage_categorize_summarize(articles)

            # Stage 4: VERIFY
            if not self.skip_verify:
                processed = self._stage_verify(processed)
            else:
                logger.info("[VERIFY] Skipped (--skip-verify)")
                for p in processed:
                    p["credibility_score"] = p.get("credibility_score", 5)
                self.stats.verified = len(processed)

            # Stage 5: PUBLISH
            if not self.dry_run:
                self._stage_publish(processed)
                self._published_articles = processed
            else:
                logger.info("[PUBLISH] Skipped (--dry-run)")
                self._published_articles = processed

        except Exception as exc:
            msg = f"Pipeline fatal error: {exc}"
            logger.error(msg)
            logger.debug(traceback.format_exc())
            self.stats.errors.append(msg)
        finally:
            if run_id is not None:
                status = "success" if not self.stats.errors else "completed_with_errors"
                try:
                    db_ops.end_run(
                        self.conn, run_id, status=status,
                        articles_collected=self.stats.collected,
                        articles_processed=self.stats.categorized,
                        articles_published=self.stats.published,
                        error_message="; ".join(self.stats.errors[:5]) if self.stats.errors else None,
                    )
                except Exception as exc:
                    logger.warning("Failed to record run end: %s", exc)

        logger.info("\n%s", self.stats.summary())
        return self.stats

    def _stage_collect(self) -> list[RawArticle]:
        """Stage 1: Collect articles from configured sources."""
        logger.info("[COLLECT] Sources: %s", self.sources)
        all_articles: list[RawArticle] = []

        for source_name in self.sources:
            collector_cls = COLLECTOR_REGISTRY.get(source_name)
            if collector_cls is None:
                logger.warning("[COLLECT] Unknown source '%s'", source_name)
                continue
            try:
                logger.info("[COLLECT] Fetching from %s ...", source_name)
                collector = collector_cls()
                articles = collector.collect()
                logger.info("[COLLECT] %s returned %d articles", source_name, len(articles))
                all_articles.extend(articles)
            except Exception as exc:
                msg = f"Collector '{source_name}' failed: {exc}"
                logger.error("[COLLECT] %s", msg)
                self.stats.errors.append(msg)

        if self.limit and len(all_articles) > self.limit:
            all_articles = all_articles[:self.limit]

        self.stats.collected = len(all_articles)
        logger.info("[COLLECT] Total: %d", self.stats.collected)
        return all_articles

    def _stage_dedup(self, articles: list[RawArticle]) -> list[RawArticle]:
        """Stage 2: Remove duplicate articles."""
        logger.info("[DEDUP] Deduplicating %d articles ...", len(articles))
        try:
            deduped = self.deduplicator.deduplicate(articles)
        except Exception as exc:
            logger.error("[DEDUP] Failed: %s", exc)
            self.stats.errors.append(f"Dedup failed: {exc}")
            deduped = articles
        self.stats.after_dedup = len(deduped)
        logger.info("[DEDUP] %d -> %d (removed %d)", len(articles), len(deduped), len(articles) - len(deduped))

        # Store raw articles in DB
        for article in deduped:
            try:
                h = RawArticle.content_hash(article.title, article.url)
                if not db_ops.check_hash_exists(self.conn, h):
                    db_ops.insert_raw_article(
                        self.conn, content_hash=h, title=article.title,
                        url=article.url, source=article.source,
                        content=article.content,
                        published_at=article.published_at.isoformat() if article.published_at else None,
                        author=article.author, language=article.language,
                    )
            except Exception:
                pass  # duplicate or DB error, continue

        return deduped

    def _stage_categorize_summarize(self, articles: list[RawArticle]) -> list[dict[str, Any]]:
        """Stage 3: Categorize and summarize each article."""
        logger.info("[CATEGORIZE+SUMMARIZE] Processing %d articles ...", len(articles))
        processed: list[dict[str, Any]] = []

        for idx, article in enumerate(articles, 1):
            try:
                logger.debug("[CATEGORIZE+SUMMARIZE] (%d/%d) %s", idx, len(articles), article.title[:60])

                # Categorize
                cat_result = self.categorizer.categorize(article.title, article.content)

                # Summarize
                summary = self.summarizer.summarize(article.title, article.content, article.source)

                # Build processed dict
                item: dict[str, Any] = {
                    "title": article.title,
                    "url": article.url,
                    "source": article.source,
                    "content": article.content,
                    "published_at": article.published_at,
                    "date": article.published_at.isoformat() if article.published_at else "",
                    "author": article.author,
                    "language": article.language,
                    "theme": cat_result.theme,
                    "theme_confidence": cat_result.confidence,
                    "theme_reasoning": cat_result.reasoning,
                    "summary_ko": summary["summary_ko"],
                    "summary_kr": summary["summary_ko"],  # alias for markdown publisher
                    "summary_en": summary["summary_en"],
                    "key_facts": summary["key_facts"],
                }

                # Apply theme filter
                if self.theme and item["theme"] != self.theme.lower():
                    continue

                processed.append(item)
            except Exception as exc:
                msg = f"Categorize/Summarize failed for '{article.title[:60]}': {exc}"
                logger.error("[CATEGORIZE+SUMMARIZE] %s", msg)
                self.stats.errors.append(msg)

        self.stats.categorized = len(processed)
        logger.info("[CATEGORIZE+SUMMARIZE] Processed: %d", self.stats.categorized)
        return processed

    def _stage_verify(self, articles: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Stage 4: Run credibility verification."""
        logger.info("[VERIFY] Verifying %d articles ...", len(articles))
        settings = get_settings()
        threshold = getattr(settings, "credibility", {}).get("threshold", 7)

        for idx, article in enumerate(articles, 1):
            title = article.get("title", "unknown")
            try:
                logger.debug("[VERIFY] (%d/%d) %s", idx, len(articles), title[:60])
                result = self.verifier.verify(
                    title=title,
                    content=article.get("content", ""),
                    source=article.get("source", ""),
                )
                article["credibility_score"] = result["score"]
                article["claims"] = result["claims"]
                article["verification_reasoning"] = result["reasoning"]
                article["trusted_source_boost"] = result["trusted_source_boost"]
            except Exception as exc:
                msg = f"Verification failed for '{title[:60]}': {exc}"
                logger.error("[VERIFY] %s", msg)
                self.stats.errors.append(msg)
                article["credibility_score"] = 0

        # Filter by threshold
        verified = [a for a in articles if a.get("credibility_score", 0) >= threshold]
        self.stats.verified = len(verified)
        logger.info("[VERIFY] %d/%d passed threshold (>=%d)", len(verified), len(articles), threshold)
        return verified

    def _stage_publish(self, articles: list[dict[str, Any]]) -> None:
        """Stage 5: Publish articles to Markdown and Notion."""
        logger.info("[PUBLISH] Publishing %d articles ...", len(articles))
        count = 0

        for article in articles:
            title = article.get("title", "unknown")

            # Markdown
            try:
                path = self.md_publisher.publish(article)
                logger.debug("[PUBLISH] Markdown: %s", path)
            except Exception as exc:
                msg = f"Markdown publish failed for '{title[:60]}': {exc}"
                logger.error("[PUBLISH] %s", msg)
                self.stats.errors.append(msg)

            # Notion
            if self.notion_publisher is not None:
                try:
                    page_id = self.notion_publisher.publish(article)
                    logger.debug("[PUBLISH] Notion: %s", page_id)
                except Exception as exc:
                    msg = f"Notion publish failed for '{title[:60]}': {exc}"
                    logger.error("[PUBLISH] %s", msg)
                    self.stats.errors.append(msg)

            count += 1

        self.stats.published = count
        logger.info("[PUBLISH] Published: %d", self.stats.published)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Global Issue Scanner - Pipeline Orchestrator")
    parser.add_argument("--dry-run", action="store_true", help="Collect and categorize only; no publish.")
    parser.add_argument("--theme", type=str, default=None, help="Filter to a single theme slug.")
    parser.add_argument("--limit", type=int, default=None, help="Max articles to process.")
    parser.add_argument("--skip-verify", action="store_true", help="Skip credibility verification.")
    parser.add_argument("--sources", type=str, default=None,
                        help=f"Comma-separated sources. Available: {', '.join(COLLECTOR_REGISTRY.keys())}.")
    parser.add_argument("--send-email", action="store_true", help="Send summary report via email after run.")
    return parser.parse_args(argv)


def _send_email_report(stats: RunStats, published_articles: list[dict[str, Any]]) -> None:
    """Attempt to send an email report. Failures are logged but not fatal."""
    try:
        from src.publishers.email_publisher import EmailPublisher
        emailer = EmailPublisher()
        stats_dict = {
            "collected": stats.collected,
            "after_dedup": stats.after_dedup,
            "categorized": stats.categorized,
            "verified": stats.verified,
            "published": stats.published,
            "errors": stats.errors,
        }
        emailer.send_report(stats_dict, published_articles)
    except EnvironmentError:
        logger.info("Email not configured; skipping email report.")
    except Exception as exc:
        logger.error("Email report failed: %s", exc)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    sources = [s.strip() for s in args.sources.split(",") if s.strip()] if args.sources else None

    pipeline = Pipeline(
        dry_run=args.dry_run, theme=args.theme, limit=args.limit,
        skip_verify=args.skip_verify, sources=sources,
    )
    stats = pipeline.run()

    # Send email if requested or if EMAIL_TO is configured
    if args.send_email or os.environ.get("EMAIL_TO"):
        _send_email_report(stats, getattr(pipeline, '_published_articles', []))

    if stats.errors:
        sys.exit(1)


if __name__ == "__main__":
    main()
