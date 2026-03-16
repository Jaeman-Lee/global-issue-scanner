"""Structured logging for the Global Issue Scanner.

Provides JSON-formatted file output with rotating log files and a
coloured console handler for development convenience.

Usage::

    from src.utils.logger import get_logger
    logger = get_logger(__name__)
    logger.info("Pipeline started", extra={"run_id": 42})
"""

from __future__ import annotations

import json
import logging
import sys
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any


# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
LOG_DIR = PROJECT_ROOT / "logs"
LOG_DIR.mkdir(parents=True, exist_ok=True)

DEFAULT_LOG_FILE = LOG_DIR / "global_issue_scanner.log"
ERROR_LOG_FILE = LOG_DIR / "error.log"

MAX_BYTES = 10 * 1024 * 1024  # 10 MB per file
BACKUP_COUNT = 5


# ---------------------------------------------------------------------------
# JSON formatter (for file output)
# ---------------------------------------------------------------------------

class JSONFormatter(logging.Formatter):
    """Emit each log record as a single JSON line."""

    def format(self, record: logging.LogRecord) -> str:
        log_entry: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(
                record.created, tz=timezone.utc
            ).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "module": record.module,
            "function": record.funcName,
            "line": record.lineno,
        }

        # Include any *extra* fields the caller attached.
        for key, value in record.__dict__.items():
            if key not in logging.LogRecord(
                "", 0, "", 0, "", (), None
            ).__dict__ and key not in ("message", "msg", "args"):
                try:
                    json.dumps(value)  # ensure serialisable
                    log_entry[key] = value
                except (TypeError, ValueError):
                    log_entry[key] = str(value)

        if record.exc_info and record.exc_info[1]:
            log_entry["exception"] = self.formatException(record.exc_info)

        return json.dumps(log_entry, ensure_ascii=False)


# ---------------------------------------------------------------------------
# Coloured console formatter
# ---------------------------------------------------------------------------

class ColouredFormatter(logging.Formatter):
    """Simple ANSI-coloured formatter for terminal output."""

    COLOURS = {
        "DEBUG": "\033[36m",      # cyan
        "INFO": "\033[32m",       # green
        "WARNING": "\033[33m",    # yellow
        "ERROR": "\033[31m",      # red
        "CRITICAL": "\033[1;31m", # bold red
    }
    RESET = "\033[0m"

    def format(self, record: logging.LogRecord) -> str:
        colour = self.COLOURS.get(record.levelname, self.RESET)
        timestamp = datetime.fromtimestamp(
            record.created, tz=timezone.utc
        ).strftime("%Y-%m-%d %H:%M:%S")
        msg = record.getMessage()

        formatted = (
            f"{colour}{timestamp} "
            f"[{record.levelname:<8}] "
            f"{record.name}: {msg}{self.RESET}"
        )

        if record.exc_info and record.exc_info[1]:
            formatted += "\n" + self.formatException(record.exc_info)

        return formatted


# ---------------------------------------------------------------------------
# Factory
# ---------------------------------------------------------------------------

_configured_loggers: set[str] = set()


def get_logger(
    name: str,
    *,
    level: int = logging.DEBUG,
    console_level: int = logging.INFO,
    log_file: Path | str | None = None,
) -> logging.Logger:
    """Create (or return) a named logger with file + console handlers.

    Parameters
    ----------
    name:
        Logger name, typically ``__name__``.
    level:
        Minimum level for the file handler (default ``DEBUG``).
    console_level:
        Minimum level for the console handler (default ``INFO``).
    log_file:
        Override the default log file path.

    Returns
    -------
    logging.Logger
    """
    if name in _configured_loggers:
        return logging.getLogger(name)

    logger = logging.getLogger(name)
    logger.setLevel(logging.DEBUG)  # capture everything; handlers filter
    logger.propagate = False

    # --- JSON rotating file handler (all levels) ---
    file_path = Path(log_file) if log_file else DEFAULT_LOG_FILE
    file_handler = RotatingFileHandler(
        file_path,
        maxBytes=MAX_BYTES,
        backupCount=BACKUP_COUNT,
        encoding="utf-8",
    )
    file_handler.setLevel(level)
    file_handler.setFormatter(JSONFormatter())
    logger.addHandler(file_handler)

    # --- Error-only file handler ---
    error_handler = RotatingFileHandler(
        ERROR_LOG_FILE,
        maxBytes=MAX_BYTES,
        backupCount=BACKUP_COUNT,
        encoding="utf-8",
    )
    error_handler.setLevel(logging.ERROR)
    error_handler.setFormatter(JSONFormatter())
    logger.addHandler(error_handler)

    # --- Coloured console handler ---
    console_handler = logging.StreamHandler(sys.stderr)
    console_handler.setLevel(console_level)
    console_handler.setFormatter(ColouredFormatter())
    logger.addHandler(console_handler)

    _configured_loggers.add(name)
    return logger
