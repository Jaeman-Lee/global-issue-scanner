"""Email report publisher for the Global Issue Scanner.

Sends a summary report via SMTP after each pipeline run.
Supports Gmail, Outlook, and generic SMTP servers.

Required environment variables:
    SMTP_HOST       - SMTP server hostname (default: smtp.gmail.com)
    SMTP_PORT       - SMTP port (default: 587)
    SMTP_USER       - Login username / email
    SMTP_PASSWORD   - Login password or app password
    EMAIL_TO        - Comma-separated recipient addresses
    EMAIL_FROM      - Sender address (defaults to SMTP_USER)
"""

from __future__ import annotations

import os
import smtplib
from datetime import datetime, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from typing import Any

from src.utils.logger import get_logger

logger = get_logger(__name__)


class EmailPublisher:
    """Sends pipeline run summary reports via email."""

    def __init__(self) -> None:
        self.smtp_host = os.environ.get("SMTP_HOST", "smtp.gmail.com")
        self.smtp_port = int(os.environ.get("SMTP_PORT", "587"))
        self.smtp_user = os.environ.get("SMTP_USER", "")
        self.smtp_password = os.environ.get("SMTP_PASSWORD", "")
        self.email_from = os.environ.get("EMAIL_FROM", self.smtp_user)
        self.email_to = [
            addr.strip()
            for addr in os.environ.get("EMAIL_TO", "").split(",")
            if addr.strip()
        ]

        if not self.smtp_user or not self.smtp_password or not self.email_to:
            raise EnvironmentError(
                "Email not configured. Set SMTP_USER, SMTP_PASSWORD, EMAIL_TO."
            )

    def send_report(
        self,
        stats: dict[str, Any],
        articles: list[dict[str, Any]],
    ) -> None:
        """Send a pipeline run summary email.

        Args:
            stats: Pipeline run statistics dict with keys:
                collected, after_dedup, categorized, verified, published, errors
            articles: List of published article dicts (for the digest).
        """
        now = datetime.now(timezone.utc)
        subject = self._build_subject(stats, now)
        html_body = self._build_html(stats, articles, now)
        text_body = self._build_text(stats, articles, now)

        msg = MIMEMultipart("alternative")
        msg["Subject"] = subject
        msg["From"] = self.email_from
        msg["To"] = ", ".join(self.email_to)

        msg.attach(MIMEText(text_body, "plain", "utf-8"))
        msg.attach(MIMEText(html_body, "html", "utf-8"))

        try:
            with smtplib.SMTP(self.smtp_host, self.smtp_port, timeout=30) as server:
                server.ehlo()
                server.starttls()
                server.ehlo()
                server.login(self.smtp_user, self.smtp_password)
                server.sendmail(self.email_from, self.email_to, msg.as_string())
            logger.info("Email report sent to %s", ", ".join(self.email_to))
        except Exception as exc:
            logger.error("Failed to send email report: %s", exc)
            raise

    # ------------------------------------------------------------------
    # Content builders
    # ------------------------------------------------------------------

    @staticmethod
    def _build_subject(stats: dict[str, Any], now: datetime) -> str:
        date_str = now.strftime("%Y-%m-%d %H:%M UTC")
        error_count = len(stats.get("errors", []))
        status = "OK" if error_count == 0 else f"{error_count} errors"
        published = stats.get("published", 0)
        return f"[Global Issue Scanner] {date_str} — {published} articles published ({status})"

    @staticmethod
    def _build_text(
        stats: dict[str, Any],
        articles: list[dict[str, Any]],
        now: datetime,
    ) -> str:
        lines: list[str] = []
        lines.append(f"Global Issue Scanner Report — {now.strftime('%Y-%m-%d %H:%M UTC')}")
        lines.append("=" * 60)
        lines.append("")
        lines.append("Pipeline Statistics:")
        lines.append(f"  Collected:    {stats.get('collected', 0)}")
        lines.append(f"  After dedup:  {stats.get('after_dedup', 0)}")
        lines.append(f"  Categorized:  {stats.get('categorized', 0)}")
        lines.append(f"  Verified:     {stats.get('verified', 0)}")
        lines.append(f"  Published:    {stats.get('published', 0)}")
        lines.append("")

        errors = stats.get("errors", [])
        if errors:
            lines.append(f"Errors ({len(errors)}):")
            for err in errors[:10]:
                lines.append(f"  - {err}")
            lines.append("")

        if articles:
            lines.append("Published Articles:")
            lines.append("-" * 40)
            # Group by theme
            by_theme: dict[str, list[dict[str, Any]]] = {}
            for a in articles:
                theme = a.get("theme", "uncategorized")
                by_theme.setdefault(theme, []).append(a)

            for theme, theme_articles in sorted(by_theme.items()):
                lines.append(f"\n[{theme.upper()}]")
                for a in theme_articles[:10]:
                    score = a.get("credibility_score", "?")
                    lines.append(f"  [{score}/10] {a.get('title', 'Untitled')}")
                    if a.get("summary_en"):
                        lines.append(f"         {a['summary_en'][:120]}")
                    if a.get("url"):
                        lines.append(f"         {a['url']}")
                    lines.append("")

        lines.append("---")
        lines.append("Global Issue Scanner — Automated Report")
        return "\n".join(lines)

    @staticmethod
    def _build_html(
        stats: dict[str, Any],
        articles: list[dict[str, Any]],
        now: datetime,
    ) -> str:
        errors = stats.get("errors", [])
        error_count = len(errors)
        status_color = "#27ae60" if error_count == 0 else "#e74c3c"
        status_text = "Success" if error_count == 0 else f"{error_count} Error(s)"

        # Group articles by theme
        by_theme: dict[str, list[dict[str, Any]]] = {}
        for a in articles:
            theme = a.get("theme", "uncategorized")
            by_theme.setdefault(theme, []).append(a)

        theme_colors = {
            "politics": "#e74c3c", "diplomacy": "#3498db", "finance": "#f39c12",
            "tech": "#9b59b6", "security": "#e67e22", "energy": "#27ae60",
        }

        # Build article sections
        article_sections = ""
        for theme, theme_articles in sorted(by_theme.items()):
            color = theme_colors.get(theme, "#95a5a6")
            article_sections += f"""
            <div style="margin-bottom:20px;">
                <h3 style="color:{color};border-bottom:2px solid {color};padding-bottom:5px;">
                    {theme.upper()} ({len(theme_articles)})
                </h3>"""
            for a in theme_articles[:10]:
                score = a.get("credibility_score", 0)
                score_color = "#27ae60" if score >= 8 else "#f39c12" if score >= 6 else "#e74c3c"
                summary_ko = a.get("summary_ko", "")
                summary_en = a.get("summary_en", "")
                url = a.get("url", "#")
                source = a.get("source", "")
                article_sections += f"""
                <div style="margin:10px 0;padding:12px;border-left:4px solid {color};background:#f9f9f9;">
                    <div style="font-size:14px;font-weight:bold;">
                        <span style="color:{score_color};font-size:12px;margin-right:6px;">[{score}/10]</span>
                        <a href="{url}" style="color:#2c3e50;text-decoration:none;">{a.get('title', 'Untitled')}</a>
                    </div>
                    <div style="font-size:11px;color:#7f8c8d;margin:4px 0;">{source}</div>
                    <div style="font-size:13px;color:#2c3e50;margin:6px 0;">{summary_ko}</div>
                    <div style="font-size:12px;color:#555;margin:4px 0;">{summary_en}</div>
                </div>"""
            article_sections += "</div>"

        # Error section
        error_section = ""
        if errors:
            error_items = "".join(f"<li style='font-size:12px;color:#c0392b;'>{e}</li>" for e in errors[:10])
            error_section = f"""
            <div style="margin-top:20px;padding:12px;background:#fdf2f2;border-radius:6px;">
                <h3 style="color:#e74c3c;margin-top:0;">Errors ({error_count})</h3>
                <ul style="margin:0;padding-left:20px;">{error_items}</ul>
            </div>"""

        html = f"""<!DOCTYPE html>
<html>
<head><meta charset="utf-8"></head>
<body style="font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;max-width:700px;margin:0 auto;padding:20px;background:#fff;">
    <div style="background:linear-gradient(135deg,#2c3e50,#3498db);color:#fff;padding:20px;border-radius:8px 8px 0 0;">
        <h1 style="margin:0;font-size:20px;">Global Issue Scanner</h1>
        <p style="margin:5px 0 0;font-size:13px;opacity:0.9;">{now.strftime('%Y-%m-%d %H:%M UTC')}</p>
    </div>

    <div style="border:1px solid #e0e0e0;border-top:none;padding:20px;border-radius:0 0 8px 8px;">
        <div style="display:flex;gap:12px;flex-wrap:wrap;margin-bottom:20px;">
            <div style="flex:1;min-width:100px;text-align:center;padding:10px;background:#f0f7ff;border-radius:6px;">
                <div style="font-size:24px;font-weight:bold;color:#2c3e50;">{stats.get('collected', 0)}</div>
                <div style="font-size:11px;color:#7f8c8d;">Collected</div>
            </div>
            <div style="flex:1;min-width:100px;text-align:center;padding:10px;background:#f0f7ff;border-radius:6px;">
                <div style="font-size:24px;font-weight:bold;color:#2c3e50;">{stats.get('verified', 0)}</div>
                <div style="font-size:11px;color:#7f8c8d;">Verified</div>
            </div>
            <div style="flex:1;min-width:100px;text-align:center;padding:10px;background:#f0f7ff;border-radius:6px;">
                <div style="font-size:24px;font-weight:bold;color:#2c3e50;">{stats.get('published', 0)}</div>
                <div style="font-size:11px;color:#7f8c8d;">Published</div>
            </div>
            <div style="flex:1;min-width:100px;text-align:center;padding:10px;background:{'#f0fff0' if error_count == 0 else '#fff0f0'};border-radius:6px;">
                <div style="font-size:24px;font-weight:bold;color:{status_color};">{status_text}</div>
                <div style="font-size:11px;color:#7f8c8d;">Status</div>
            </div>
        </div>

        {article_sections}
        {error_section}

        <div style="margin-top:24px;padding-top:12px;border-top:1px solid #eee;text-align:center;font-size:11px;color:#bbb;">
            Global Issue Scanner — Automated Report via GitHub Actions
        </div>
    </div>
</body>
</html>"""
        return html
