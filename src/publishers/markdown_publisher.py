"""Markdown publisher for the Global Issue Scanner.

Generates local Markdown files with YAML frontmatter for each processed article.
Output is organized by date and theme under data/output/.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from src.utils.config import get_settings
from src.utils.logger import get_logger

logger = get_logger(__name__)


class MarkdownPublisher:
    """Publishes processed article data as Markdown files with YAML frontmatter."""

    def __init__(self, output_base: str | None = None) -> None:
        settings = get_settings()
        output_cfg = getattr(settings, "output", {})
        default_path = output_cfg.get("path", "data/output") if isinstance(output_cfg, dict) else "data/output"
        self.output_base = Path(output_base or default_path)

    def publish(self, article_data: dict[str, Any]) -> str:
        """Write a processed article to a Markdown file.

        Args:
            article_data: Dictionary containing article fields such as title,
                source, url, date, theme, credibility_score, language,
                summary_kr, summary_en, key_facts, claims, and verification.

        Returns:
            Absolute file path of the written Markdown file.
        """
        now = datetime.now(timezone.utc)
        date_str = now.strftime("%Y-%m-%d")
        timestamp = now.strftime("%H%M%S")
        theme = self._sanitize_filename(article_data.get("theme", "uncategorized"))
        title = self._sanitize_filename(article_data.get("title", "untitled"))

        # Truncate title to avoid filesystem path-length limits
        if len(title) > 120:
            title = title[:120]

        filename = f"{timestamp}_{title}.md"
        output_dir = self.output_base / date_str / theme
        output_dir.mkdir(parents=True, exist_ok=True)
        file_path = output_dir / filename

        content = self._build_content(article_data)

        file_path.write_text(content, encoding="utf-8")
        logger.info("Published markdown: %s", file_path)
        return str(file_path.resolve())

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _sanitize_filename(name: str) -> str:
        """Convert an arbitrary string into a safe filesystem name."""
        # Normalize unicode, strip accents
        name = unicodedata.normalize("NFKD", name)
        name = name.encode("ascii", "ignore").decode("ascii")
        # Replace whitespace and unsafe characters
        name = re.sub(r"[^\w\s-]", "", name).strip()
        name = re.sub(r"[\s]+", "_", name)
        name = re.sub(r"_+", "_", name)
        return name.lower() or "untitled"

    @staticmethod
    def _build_content(data: dict[str, Any]) -> str:
        """Render the full Markdown document including frontmatter and body."""
        lines: list[str] = []

        # --- YAML frontmatter ---
        lines.append("---")
        lines.append(f"title: \"{_yaml_escape(data.get('title', ''))}\"")
        lines.append(f"source: \"{_yaml_escape(data.get('source', ''))}\"")
        lines.append(f"url: \"{_yaml_escape(data.get('url', ''))}\"")
        lines.append(f"date: \"{_yaml_escape(str(data.get('date', '')))}\"")
        lines.append(f"theme: \"{_yaml_escape(data.get('theme', ''))}\"")
        lines.append(f"credibility_score: {data.get('credibility_score', 0)}")
        lines.append(f"language: \"{_yaml_escape(data.get('language', 'ko'))}\"")
        lines.append("---")
        lines.append("")

        # --- Title ---
        lines.append(f"# {data.get('title', 'Untitled')}")
        lines.append("")

        # --- Summary (KR) ---
        lines.append("## Summary (KR)")
        lines.append("")
        lines.append(data.get("summary_kr", "_No Korean summary available._"))
        lines.append("")

        # --- Summary (EN) ---
        lines.append("## Summary (EN)")
        lines.append("")
        lines.append(data.get("summary_en", "_No English summary available._"))
        lines.append("")

        # --- Key Facts ---
        lines.append("## Key Facts")
        lines.append("")
        key_facts = data.get("key_facts", [])
        if key_facts:
            for fact in key_facts:
                lines.append(f"- {fact}")
        else:
            lines.append("_No key facts extracted._")
        lines.append("")

        # --- Claims & Verification ---
        lines.append("## Claims & Verification")
        lines.append("")
        claims = data.get("claims", [])
        if claims:
            for claim in claims:
                if isinstance(claim, dict):
                    status = claim.get("status", "unverified")
                    text = claim.get("text", str(claim))
                    lines.append(f"- **[{status.upper()}]** {text}")
                else:
                    lines.append(f"- {claim}")
        else:
            lines.append("_No claims extracted._")
        lines.append("")

        # --- Source ---
        lines.append("## Source")
        lines.append("")
        url = data.get("url", "")
        source = data.get("source", "Unknown")
        if url:
            lines.append(f"[{source}]({url})")
        else:
            lines.append(f"{source}")
        lines.append("")

        return "\n".join(lines)


def _yaml_escape(value: str) -> str:
    """Escape special characters for safe embedding in YAML double-quoted strings."""
    return value.replace("\\", "\\\\").replace('"', '\\"')
