"""3-stage AI credibility verification engine for the Global Issue Scanner.

Stage 1 - Claim Extraction: Identify verifiable factual claims via Claude.
Stage 2 - Cross-Search: Find supporting/contradicting sources via DuckDuckGo.
Stage 3 - Credibility Scoring: Synthesise evidence into a 1-10 score.

Trusted sources (Reuters, AP, BBC, Yonhap) receive a +2 score boost.
"""

from __future__ import annotations

import json
import time
from typing import Any, TypedDict

import anthropic
from duckduckgo_search import DDGS

from src.utils.logger import get_logger

logger = get_logger(__name__)

MODEL = "claude-sonnet-4-6"
MAX_RETRIES = 3
RETRY_DELAY_SECONDS = 2.0

TRUSTED_SOURCES: set[str] = {
    "reuters", "ap", "associated press", "bbc", "yonhap", "yonhap news", "afp",
}
TRUSTED_SOURCE_BOOST = 2
MAX_SCORE = 10
MAX_CLAIMS = 8
MAX_SEARCH_RESULTS_PER_CLAIM = 5


class ClaimEvidence(TypedDict):
    claim: str
    search_results: list[dict[str, str]]


class VerificationResult(TypedDict):
    score: int
    claims: list[str]
    evidence: list[ClaimEvidence]
    reasoning: str
    trusted_source_boost: int


CLAIM_EXTRACTION_SYSTEM = """\
You are a precision fact-checking assistant. Given a news article, extract \
verifiable factual claims.

Rules:
- Extract ONLY concrete, verifiable factual claims (dates, numbers, events, quotes).
- Do NOT extract opinions, predictions, or vague statements.
- Return a JSON array of strings, each being one claim.
- Return between 1 and {max_claims} claims.
- Respond ONLY with valid JSON (no markdown fences).
"""

SCORING_SYSTEM = """\
You are an expert credibility analyst. Assess the article's overall credibility on 1-10.

Scoring guide:
  1-3: Mostly unverifiable or contradicted.
  4-6: Mixed — some claims verified, others not.
  7-8: Most claims verified; minor gaps.
  9-10: All major claims verified by multiple credible sources.

Respond ONLY with valid JSON (no markdown fences):
{{"score": <integer 1-10>, "reasoning": "<2-4 sentences>"}}
"""


class CredibilityVerifier:
    """3-stage credibility verification engine."""

    def __init__(self) -> None:
        self._client: anthropic.Anthropic | None = None
        self._ddgs: DDGS | None = None

    def verify(self, title: str, content: str, source: str = "") -> VerificationResult:
        """Run the full 3-stage credibility verification pipeline."""
        boost = self._compute_trusted_boost(source)

        # Fast path: trusted sources skip expensive verification
        if boost > 0:
            logger.info("Trusted source detected ('%s') — +%d boost", source, boost)
            base_score = 8
            final_score = min(base_score + boost, MAX_SCORE)
            if final_score >= 9:
                logger.info("Skipping full verification for trusted source (score %d)", final_score)
                return VerificationResult(
                    score=final_score, claims=[], evidence=[],
                    reasoning=f"Trusted source ({source}). Base {base_score} + {boost} boost = {final_score}.",
                    trusted_source_boost=boost,
                )

        # Stage 1: Claim extraction
        logger.info("Stage 1 — Extracting claims from '%s'", title[:60])
        claims = self._extract_claims(title, content)
        if not claims:
            logger.warning("No verifiable claims extracted; assigning score 5")
            return VerificationResult(
                score=min(5 + boost, MAX_SCORE), claims=[], evidence=[],
                reasoning="No verifiable factual claims could be extracted.",
                trusted_source_boost=boost,
            )

        # Stage 2: Cross-search
        logger.info("Stage 2 — Searching evidence for %d claims", len(claims))
        evidence = self._cross_search(claims)

        # Stage 3: Credibility scoring
        logger.info("Stage 3 — Scoring credibility")
        base_score, reasoning = self._score_credibility(title, content, claims, evidence)
        final_score = min(base_score + boost, MAX_SCORE)

        if boost > 0:
            reasoning += f" [Trusted source boost: +{boost}, final {final_score}]"

        logger.info("Verification complete for '%s': score=%d", title[:60], final_score)
        return VerificationResult(
            score=final_score, claims=claims, evidence=evidence,
            reasoning=reasoning, trusted_source_boost=boost,
        )

    def _extract_claims(self, title: str, content: str) -> list[str]:
        content_text = content[:5000] if content else ""
        system_prompt = CLAIM_EXTRACTION_SYSTEM.format(max_claims=MAX_CLAIMS)
        user_message = f"Title: {title}\n\nContent:\n{content_text}"

        raw = self._call_claude(system=system_prompt, user=user_message, max_tokens=1024, purpose="claim extraction")
        try:
            claims = json.loads(raw)
            if not isinstance(claims, list):
                raise TypeError(f"Expected list, got {type(claims).__name__}")
            return [str(c).strip() for c in claims if c][:MAX_CLAIMS]
        except (json.JSONDecodeError, TypeError) as exc:
            logger.error("Failed to parse claims: %s", exc)
            return []

    def _cross_search(self, claims: list[str]) -> list[ClaimEvidence]:
        evidence: list[ClaimEvidence] = []
        for claim in claims:
            results = self._search_claim(claim)
            evidence.append(ClaimEvidence(claim=claim, search_results=results))
        return evidence

    def _search_claim(self, claim: str) -> list[dict[str, str]]:
        results: list[dict[str, str]] = []
        try:
            ddgs = self._get_ddgs()
            raw_results = ddgs.text(claim, max_results=MAX_SEARCH_RESULTS_PER_CLAIM)
            for r in raw_results:
                results.append({
                    "title": r.get("title", ""),
                    "body": r.get("body", ""),
                    "href": r.get("href", ""),
                })
        except Exception:
            logger.warning("DuckDuckGo search failed for claim: '%s'", claim[:80], exc_info=True)
        return results

    def _score_credibility(
        self, title: str, content: str, claims: list[str], evidence: list[ClaimEvidence]
    ) -> tuple[int, str]:
        content_text = content[:4000] if content else ""
        claims_json = json.dumps(claims, ensure_ascii=False, indent=2)
        evidence_summary = [
            {"claim": ev["claim"], "sources": [{"title": r["title"], "snippet": r["body"][:200]} for r in ev["search_results"]]}
            for ev in evidence
        ]
        evidence_json = json.dumps(evidence_summary, ensure_ascii=False, indent=2)

        user_message = (
            f"=== ORIGINAL ARTICLE ===\nTitle: {title}\nContent: {content_text}\n\n"
            f"=== EXTRACTED CLAIMS ===\n{claims_json}\n\n"
            f"=== SEARCH EVIDENCE ===\n{evidence_json}"
        )

        raw = self._call_claude(system=SCORING_SYSTEM, user=user_message, max_tokens=512, purpose="credibility scoring")
        try:
            data = json.loads(raw)
            score = max(1, min(int(data.get("score", 5)), MAX_SCORE))
            reasoning = str(data.get("reasoning", ""))
            return score, reasoning
        except (json.JSONDecodeError, TypeError, ValueError) as exc:
            logger.error("Failed to parse credibility score: %s", exc)
            return 5, "Could not parse scoring response; defaulting to 5."

    @staticmethod
    def _compute_trusted_boost(source: str) -> int:
        source_lower = source.strip().lower()
        if not source_lower:
            return 0
        for trusted in TRUSTED_SOURCES:
            if trusted in source_lower or source_lower in trusted:
                return TRUSTED_SOURCE_BOOST
        return 0

    @property
    def client(self) -> anthropic.Anthropic:
        if self._client is None:
            self._client = anthropic.Anthropic()
        return self._client

    def _get_ddgs(self) -> DDGS:
        if self._ddgs is None:
            self._ddgs = DDGS()
        return self._ddgs

    def _call_claude(self, *, system: str, user: str, max_tokens: int, purpose: str) -> str:
        last_error: Exception | None = None
        for attempt in range(1, MAX_RETRIES + 1):
            try:
                response = self.client.messages.create(
                    model=MODEL, max_tokens=max_tokens, system=system,
                    messages=[{"role": "user", "content": user}],
                )
                return response.content[0].text.strip()
            except anthropic.RateLimitError as exc:
                last_error = exc
                wait = RETRY_DELAY_SECONDS * (2 ** (attempt - 1))
                logger.warning("Rate limited during %s (attempt %d/%d); retrying in %.1fs", purpose, attempt, MAX_RETRIES, wait)
                time.sleep(wait)
            except anthropic.APIStatusError as exc:
                last_error = exc
                if exc.status_code and exc.status_code >= 500:
                    wait = RETRY_DELAY_SECONDS * (2 ** (attempt - 1))
                    logger.warning("Server error during %s (attempt %d/%d); retrying", purpose, attempt, MAX_RETRIES)
                    time.sleep(wait)
                else:
                    raise
            except anthropic.APIConnectionError as exc:
                last_error = exc
                wait = RETRY_DELAY_SECONDS * (2 ** (attempt - 1))
                logger.warning("Connection error during %s; retrying", purpose)
                time.sleep(wait)
        raise RuntimeError(f"Claude API call for {purpose} failed after {MAX_RETRIES} attempts: {last_error}")
