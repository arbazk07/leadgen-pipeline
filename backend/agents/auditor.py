"""
Audit Agent
───────────
Orchestrates the dual-LLM pipeline:
  1. Vision Pass  → fast multimodal model identifies 2–3 severe UI/UX bugs
  2. Reasoning Pass → primary LLM combines HTML context + bugs into a personalized pitch

Returns a structured AuditResult ready for DB persistence and HITL review.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Optional

from backend.agents.scraper import ScrapeResult
from backend.services.llm_client import LLMClient, LLMResponse, create_llm_client, create_vision_client
from prompts.templates import (
    VISION_SYSTEM_PROMPT,
    VISION_USER_PROMPT,
    REASONING_SYSTEM_PROMPT,
    build_reasoning_user_prompt,
)

logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────
# OUTPUT DATACLASS
# ─────────────────────────────────────────────

@dataclass
class AuditScore:
    technical: int = 0      # 0–100
    conversion: int = 0     # 0–100
    mobile: int = 0         # 0–100
    top_issues: list[str] = field(default_factory=list)


@dataclass
class AuditResult:
    lead_url: str
    success: bool

    # Vision analysis
    vision_bugs: list[str] = field(default_factory=list)

    # Reasoning analysis
    company_name: Optional[str] = None
    industry: Optional[str] = None
    primary_bug: Optional[str] = None
    missing_revenue_driver: Optional[str] = None
    audit_score: Optional[AuditScore] = None

    # Generated pitch
    email_subject: Optional[str] = None
    email_body: Optional[str] = None
    follow_up_angle: Optional[str] = None

    # Meta
    vision_tokens: int = 0
    reasoning_tokens: int = 0
    vision_latency_ms: int = 0
    reasoning_latency_ms: int = 0
    error: Optional[str] = None

    @property
    def total_tokens(self) -> int:
        return self.vision_tokens + self.reasoning_tokens

    def to_dict(self) -> dict:
        return {
            "lead_url": self.lead_url,
            "success": self.success,
            "vision_bugs": self.vision_bugs,
            "company_name": self.company_name,
            "industry": self.industry,
            "primary_bug": self.primary_bug,
            "missing_revenue_driver": self.missing_revenue_driver,
            "audit_score": {
                "technical": self.audit_score.technical if self.audit_score else 0,
                "conversion": self.audit_score.conversion if self.audit_score else 0,
                "mobile": self.audit_score.mobile if self.audit_score else 0,
                "top_issues": self.audit_score.top_issues if self.audit_score else [],
            } if self.audit_score else None,
            "email_subject": self.email_subject,
            "email_body": self.email_body,
            "follow_up_angle": self.follow_up_angle,
        }


# ─────────────────────────────────────────────
# AUDIT AGENT
# ─────────────────────────────────────────────

class AuditAgent:
    """
    Dual-LLM audit pipeline.

    Pass separate clients for vision and reasoning if you want to use
    different providers/models for each (recommended for cost optimization).

    Example:
        vision_client = create_vision_client()     # cheap: gpt-4o-mini or groq-llama-vision
        reasoning_client = create_llm_client()     # powerful: claude or gpt-4o
        agent = AuditAgent(vision_client, reasoning_client)
        result = await agent.audit(scrape_result)
    """

    def __init__(
        self,
        vision_client: LLMClient,
        reasoning_client: LLMClient,
    ):
        self.vision_client = vision_client
        self.reasoning_client = reasoning_client

    async def audit(self, scrape: ScrapeResult) -> AuditResult:
        """Full audit pipeline for a single scraped page."""
        result = AuditResult(lead_url=scrape.url, success=False)

        if not scrape.success:
            result.error = f"Scrape failed: {scrape.error}"
            return result

        # ── Step 1: Vision Pass ────────────────────
        try:
            vision_response = await self._run_vision_pass(scrape)
            result.vision_bugs = self._parse_vision_bugs(vision_response.content)
            result.vision_tokens = vision_response.total_tokens
            result.vision_latency_ms = vision_response.latency_ms
            logger.info(f"Vision pass OK: {scrape.url} — {len(result.vision_bugs)} bugs found")
        except Exception as e:
            logger.error(f"Vision pass failed for {scrape.url}: {e}")
            result.vision_bugs = ["Could not complete visual analysis"]
            result.error = f"Vision error: {e}"

        # ── Step 2: Reasoning + Copywriting Pass ───
        try:
            reasoning_data, reasoning_response = await self._run_reasoning_pass(scrape, result.vision_bugs)
            self._populate_from_reasoning(result, reasoning_data)
            result.reasoning_tokens = reasoning_response.total_tokens
            result.reasoning_latency_ms = reasoning_response.latency_ms
            result.success = True
            logger.info(f"Reasoning pass OK: {scrape.url} — pitch generated")
        except Exception as e:
            logger.error(f"Reasoning pass failed for {scrape.url}: {e}")
            result.error = (result.error or "") + f" | Reasoning error: {e}"

        return result

    async def _run_vision_pass(self, scrape: ScrapeResult) -> LLMResponse:
        if scrape.screenshot_bytes:
            return await self.vision_client.vision(
                system_prompt=VISION_SYSTEM_PROMPT,
                user_prompt=VISION_USER_PROMPT,
                image_bytes=scrape.screenshot_bytes,
            )
        elif scrape.screenshot_path:
            return await self.vision_client.vision(
                system_prompt=VISION_SYSTEM_PROMPT,
                user_prompt=VISION_USER_PROMPT,
                image_path=scrape.screenshot_path,
            )
        else:
            raise ValueError("No screenshot available for vision pass")

    async def _run_reasoning_pass(
        self,
        scrape: ScrapeResult,
        vision_bugs: list[str],
    ) -> tuple[dict, LLMResponse]:
        user_prompt = build_reasoning_user_prompt(
            target_url=scrape.url,
            page_title=scrape.page_title or "",
            meta_description=scrape.meta_description or "",
            h1_headers=scrape.h1_headers,
            page_text_excerpt=scrape.page_text or "",
            vision_bugs=vision_bugs,
        )

        parsed, response = await self.reasoning_client.json_chat(
            system_prompt=REASONING_SYSTEM_PROMPT,
            user_prompt=user_prompt,
        )
        return parsed, response

    def _parse_vision_bugs(self, raw_text: str) -> list[str]:
        """Extract numbered bug list from vision model output."""
        lines = raw_text.strip().split("\n")
        bugs = []
        for line in lines:
            line = line.strip()
            if line and line[0].isdigit():
                # Remove leading "1. " or "1) "
                cleaned = line.lstrip("0123456789.-) ").strip()
                if cleaned:
                    bugs.append(cleaned)
        return bugs[:3]  # cap at 3

    def _populate_from_reasoning(self, result: AuditResult, data: dict) -> None:
        result.company_name = data.get("company_name")
        result.industry = data.get("industry")
        result.primary_bug = data.get("primary_bug")
        result.missing_revenue_driver = data.get("missing_revenue_driver")
        result.email_subject = data.get("email_subject")
        result.email_body = data.get("email_body")
        result.follow_up_angle = data.get("follow_up_angle")

        score_data = data.get("audit_summary", {})
        result.audit_score = AuditScore(
            technical=score_data.get("technical_score", 0),
            conversion=score_data.get("conversion_score", 0),
            mobile=score_data.get("mobile_score", 0),
            top_issues=score_data.get("top_issues", []),
        )


# ─────────────────────────────────────────────
# CONVENIENCE FACTORY
# ─────────────────────────────────────────────

def create_audit_agent() -> AuditAgent:
    """Create an AuditAgent using environment-configured LLM clients."""
    return AuditAgent(
        vision_client=create_vision_client(),
        reasoning_client=create_llm_client(),
    )
