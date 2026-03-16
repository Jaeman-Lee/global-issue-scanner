"""SQLite schema and initialisation for the Global Issue Scanner.

Creates all required tables with WAL mode enabled for concurrent reads.

Usage::

    from src.database.schema import init_db
    conn = init_db()            # uses default path from settings
    conn = init_db("/tmp/test.db")  # explicit path
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Optional

_PRAGMAS = [
    "PRAGMA journal_mode=WAL;",
    "PRAGMA busy_timeout=5000;",
    "PRAGMA synchronous=NORMAL;",
    "PRAGMA foreign_keys=ON;",
]

_TABLES = """
-- =========================================================================
-- raw_articles: ingested straight from collectors before any processing
-- =========================================================================
CREATE TABLE IF NOT EXISTS raw_articles (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    content_hash    TEXT    NOT NULL UNIQUE,
    title           TEXT    NOT NULL,
    url             TEXT    NOT NULL,
    source          TEXT    NOT NULL,
    content         TEXT,
    published_at    TEXT,
    author          TEXT,
    language        TEXT    DEFAULT 'en',
    extra_meta      TEXT,          -- JSON blob
    collected_at    TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    is_processed    INTEGER NOT NULL DEFAULT 0,
    run_id          INTEGER,
    FOREIGN KEY (run_id) REFERENCES run_log(id)
);

CREATE INDEX IF NOT EXISTS idx_raw_articles_hash        ON raw_articles(content_hash);
CREATE INDEX IF NOT EXISTS idx_raw_articles_processed   ON raw_articles(is_processed);
CREATE INDEX IF NOT EXISTS idx_raw_articles_source      ON raw_articles(source);
CREATE INDEX IF NOT EXISTS idx_raw_articles_collected    ON raw_articles(collected_at);

-- =========================================================================
-- processed_articles: after Claude categorisation / enrichment
-- =========================================================================
CREATE TABLE IF NOT EXISTS processed_articles (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    raw_article_id  INTEGER NOT NULL UNIQUE,
    themes          TEXT,          -- JSON array e.g. ["politics","security"]
    entities        TEXT,          -- JSON array of extracted entities
    importance      INTEGER,       -- 1-10
    summary_ko      TEXT,
    processed_at    TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    is_verified     INTEGER NOT NULL DEFAULT 0,
    FOREIGN KEY (raw_article_id) REFERENCES raw_articles(id)
);

CREATE INDEX IF NOT EXISTS idx_processed_verified  ON processed_articles(is_verified);
CREATE INDEX IF NOT EXISTS idx_processed_themes    ON processed_articles(themes);

-- =========================================================================
-- verification_results: credibility / fact-check output
-- =========================================================================
CREATE TABLE IF NOT EXISTS verification_results (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    processed_article_id INTEGER NOT NULL UNIQUE,
    credibility_score   REAL    NOT NULL,       -- 1.0 - 10.0
    source_boost        REAL    NOT NULL DEFAULT 0,
    final_score         REAL    NOT NULL,       -- credibility_score + source_boost
    flags               TEXT,                   -- JSON array of concern strings
    reasoning           TEXT,
    cross_ref_sources   TEXT,                   -- JSON array
    verified_at         TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    FOREIGN KEY (processed_article_id) REFERENCES processed_articles(id)
);

CREATE INDEX IF NOT EXISTS idx_verification_score ON verification_results(final_score);

-- =========================================================================
-- published_log: records of articles pushed to Notion / output
-- =========================================================================
CREATE TABLE IF NOT EXISTS published_log (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    processed_article_id INTEGER NOT NULL,
    destination         TEXT    NOT NULL,        -- e.g. "notion", "markdown"
    notion_page_id      TEXT,
    published_at        TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    status              TEXT    NOT NULL DEFAULT 'success',
    error_message       TEXT,
    FOREIGN KEY (processed_article_id) REFERENCES processed_articles(id)
);

CREATE INDEX IF NOT EXISTS idx_published_article ON published_log(processed_article_id);

-- =========================================================================
-- run_log: pipeline execution tracking
-- =========================================================================
CREATE TABLE IF NOT EXISTS run_log (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at      TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    ended_at        TEXT,
    status          TEXT    NOT NULL DEFAULT 'running',  -- running | success | error
    articles_collected  INTEGER DEFAULT 0,
    articles_processed  INTEGER DEFAULT 0,
    articles_published  INTEGER DEFAULT 0,
    error_message       TEXT
);

CREATE INDEX IF NOT EXISTS idx_run_log_status ON run_log(status);
"""


def init_db(db_path: Optional[str | Path] = None) -> sqlite3.Connection:
    """Initialise the SQLite database and return an open connection.

    Parameters
    ----------
    db_path:
        File path for the database.  If *None*, the path is read from
        the project settings (``settings.database.path``).  The parent
        directory is created automatically if it does not exist.

    Returns
    -------
    sqlite3.Connection
        A connection with WAL mode and foreign keys enabled.
    """
    if db_path is None:
        from src.utils.config import get_settings
        settings = get_settings()
        db_cfg = getattr(settings, "database", {})
        db_path = db_cfg.get("path", "data/global_issues.db") if isinstance(db_cfg, dict) else "data/global_issues.db"

    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)

    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row

    # Apply pragmas
    for pragma in _PRAGMAS:
        conn.execute(pragma)

    # Create tables and indexes
    conn.executescript(_TABLES)
    conn.commit()

    return conn
