"""CRUD operations for the Global Issue Scanner database.

Every public function accepts an ``sqlite3.Connection`` as its first
argument and uses parameterised queries throughout.

Usage::

    from src.database.schema import init_db
    from src.database.operations import insert_raw_article, get_unprocessed_articles

    conn = init_db()
    insert_raw_article(conn, content_hash="abc123", title="...", ...)
    rows = get_unprocessed_articles(conn, limit=50)
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from typing import Any, Optional, Sequence


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _now_iso() -> str:
    """Return the current UTC time as an ISO-8601 string."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _json_dumps(obj: Any) -> Optional[str]:
    """Serialise *obj* to a JSON string, or return None if obj is None."""
    if obj is None:
        return None
    return json.dumps(obj, ensure_ascii=False)


# ---------------------------------------------------------------------------
# raw_articles
# ---------------------------------------------------------------------------

def insert_raw_article(
    conn: sqlite3.Connection,
    *,
    content_hash: str,
    title: str,
    url: str,
    source: str,
    content: Optional[str] = None,
    published_at: Optional[str] = None,
    author: Optional[str] = None,
    language: str = "en",
    extra_meta: Optional[dict[str, Any]] = None,
    run_id: Optional[int] = None,
) -> int:
    """Insert a raw article and return its ``id``.

    Raises ``sqlite3.IntegrityError`` if *content_hash* already exists.
    """
    cursor = conn.execute(
        """
        INSERT INTO raw_articles
            (content_hash, title, url, source, content,
             published_at, author, language, extra_meta, run_id)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            content_hash,
            title,
            url,
            source,
            content,
            published_at,
            author,
            language,
            _json_dumps(extra_meta),
            run_id,
        ),
    )
    conn.commit()
    return cursor.lastrowid  # type: ignore[return-value]


def check_hash_exists(conn: sqlite3.Connection, content_hash: str) -> bool:
    """Return True if a raw article with the given hash already exists."""
    row = conn.execute(
        "SELECT 1 FROM raw_articles WHERE content_hash = ? LIMIT 1",
        (content_hash,),
    ).fetchone()
    return row is not None


def get_unprocessed_articles(
    conn: sqlite3.Connection,
    limit: int = 100,
) -> list[sqlite3.Row]:
    """Return raw articles that have not yet been processed."""
    return conn.execute(
        """
        SELECT * FROM raw_articles
        WHERE is_processed = 0
        ORDER BY collected_at ASC
        LIMIT ?
        """,
        (limit,),
    ).fetchall()


def mark_article_processed(conn: sqlite3.Connection, raw_article_id: int) -> None:
    """Flag a raw article as processed."""
    conn.execute(
        "UPDATE raw_articles SET is_processed = 1 WHERE id = ?",
        (raw_article_id,),
    )
    conn.commit()


# ---------------------------------------------------------------------------
# processed_articles
# ---------------------------------------------------------------------------

def insert_processed_article(
    conn: sqlite3.Connection,
    *,
    raw_article_id: int,
    themes: Optional[list[str]] = None,
    entities: Optional[list[str]] = None,
    importance: Optional[int] = None,
    summary_ko: Optional[str] = None,
) -> int:
    """Insert a processed article and mark the raw article as processed.

    Returns the new ``processed_articles.id``.
    """
    cursor = conn.execute(
        """
        INSERT INTO processed_articles
            (raw_article_id, themes, entities, importance, summary_ko)
        VALUES (?, ?, ?, ?, ?)
        """,
        (
            raw_article_id,
            _json_dumps(themes),
            _json_dumps(entities),
            importance,
            summary_ko,
        ),
    )
    mark_article_processed(conn, raw_article_id)
    conn.commit()
    return cursor.lastrowid  # type: ignore[return-value]


def get_unverified_articles(
    conn: sqlite3.Connection,
    limit: int = 100,
) -> list[sqlite3.Row]:
    """Return processed articles that have not yet been verified."""
    return conn.execute(
        """
        SELECT pa.*, ra.title, ra.url, ra.source, ra.content,
               ra.published_at, ra.language
        FROM processed_articles pa
        JOIN raw_articles ra ON ra.id = pa.raw_article_id
        WHERE pa.is_verified = 0
        ORDER BY pa.processed_at ASC
        LIMIT ?
        """,
        (limit,),
    ).fetchall()


def mark_article_verified(conn: sqlite3.Connection, processed_article_id: int) -> None:
    """Flag a processed article as verified."""
    conn.execute(
        "UPDATE processed_articles SET is_verified = 1 WHERE id = ?",
        (processed_article_id,),
    )
    conn.commit()


# ---------------------------------------------------------------------------
# verification_results
# ---------------------------------------------------------------------------

def insert_verification_result(
    conn: sqlite3.Connection,
    *,
    processed_article_id: int,
    credibility_score: float,
    source_boost: float = 0.0,
    final_score: Optional[float] = None,
    flags: Optional[list[str]] = None,
    reasoning: Optional[str] = None,
    cross_ref_sources: Optional[list[str]] = None,
) -> int:
    """Insert a verification result and mark the article as verified.

    If *final_score* is not provided it defaults to
    ``credibility_score + source_boost``.

    Returns the new ``verification_results.id``.
    """
    if final_score is None:
        final_score = credibility_score + source_boost

    cursor = conn.execute(
        """
        INSERT INTO verification_results
            (processed_article_id, credibility_score, source_boost,
             final_score, flags, reasoning, cross_ref_sources)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            processed_article_id,
            credibility_score,
            source_boost,
            final_score,
            _json_dumps(flags),
            reasoning,
            _json_dumps(cross_ref_sources),
        ),
    )
    mark_article_verified(conn, processed_article_id)
    conn.commit()
    return cursor.lastrowid  # type: ignore[return-value]


def get_publishable_articles(
    conn: sqlite3.Connection,
    threshold: float = 7.0,
    limit: int = 50,
) -> list[sqlite3.Row]:
    """Return verified articles whose final score meets the threshold.

    Only articles that have *not* already been published are included.
    """
    return conn.execute(
        """
        SELECT pa.*, ra.title, ra.url, ra.source, ra.content,
               ra.published_at, ra.language,
               vr.credibility_score, vr.source_boost, vr.final_score,
               vr.flags, vr.reasoning
        FROM verification_results vr
        JOIN processed_articles pa ON pa.id = vr.processed_article_id
        JOIN raw_articles ra ON ra.id = pa.raw_article_id
        WHERE vr.final_score >= ?
          AND pa.id NOT IN (
              SELECT processed_article_id FROM published_log
              WHERE status = 'success'
          )
        ORDER BY vr.final_score DESC, pa.importance DESC
        LIMIT ?
        """,
        (threshold, limit),
    ).fetchall()


# ---------------------------------------------------------------------------
# published_log
# ---------------------------------------------------------------------------

def insert_publish_log(
    conn: sqlite3.Connection,
    *,
    processed_article_id: int,
    destination: str,
    notion_page_id: Optional[str] = None,
    status: str = "success",
    error_message: Optional[str] = None,
) -> int:
    """Record that an article was published (or that publishing failed)."""
    cursor = conn.execute(
        """
        INSERT INTO published_log
            (processed_article_id, destination, notion_page_id,
             status, error_message)
        VALUES (?, ?, ?, ?, ?)
        """,
        (
            processed_article_id,
            destination,
            notion_page_id,
            status,
            error_message,
        ),
    )
    conn.commit()
    return cursor.lastrowid  # type: ignore[return-value]


# ---------------------------------------------------------------------------
# run_log
# ---------------------------------------------------------------------------

def start_run(conn: sqlite3.Connection) -> int:
    """Create a new pipeline run record and return its ``id``."""
    cursor = conn.execute(
        "INSERT INTO run_log (started_at, status) VALUES (?, 'running')",
        (_now_iso(),),
    )
    conn.commit()
    return cursor.lastrowid  # type: ignore[return-value]


def end_run(
    conn: sqlite3.Connection,
    run_id: int,
    *,
    status: str = "success",
    articles_collected: int = 0,
    articles_processed: int = 0,
    articles_published: int = 0,
    error_message: Optional[str] = None,
) -> None:
    """Finalise a pipeline run record."""
    conn.execute(
        """
        UPDATE run_log
        SET ended_at           = ?,
            status             = ?,
            articles_collected = ?,
            articles_processed = ?,
            articles_published = ?,
            error_message      = ?
        WHERE id = ?
        """,
        (
            _now_iso(),
            status,
            articles_collected,
            articles_processed,
            articles_published,
            error_message,
            run_id,
        ),
    )
    conn.commit()
