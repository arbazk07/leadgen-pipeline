"""
Pipeline Orchestrator
─────────────────────
The top-level agent that coordinates:
  URL → Scrape → Audit (Vision + Reasoning) → DB persist → HITL queue

Supports single-lead and batch processing modes.
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime
from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.agents.auditor import AuditAgent, AuditResult, create_audit_agent
from backend.agents.scraper import PlaywrightScraper, ScrapeResult
from backend.db.models import AuditEvent, Lead, LeadStatus
from backend.db.session import get_async_session

logger = logging.getLogger(__name__)


class PipelineOrchestrator:
    """
    Main pipeline controller.

    Each lead goes through:
    DISCOVERED → SCRAPING → SCRAPED → AUDITING → AUDITED → PENDING_REVIEW
    Then a human in the HITL dashboard either:
    PENDING_REVIEW → APPROVED → (queued for send) → SENT
    PENDING_REVIEW → BLACKLISTED
    """

    def __init__(self, audit_agent: Optional[AuditAgent] = None):
        self.audit_agent = audit_agent or create_audit_agent()

    async def process_lead(self, lead_id: int) -> bool:
        """
        Full pipeline for a single lead (already in DB with DISCOVERED status).
        Returns True on success (reaches PENDING_REVIEW), False on any failure.
        """
        async with get_async_session() as session:
            lead = await session.get(Lead, lead_id)
            if not lead:
                logger.error(f"Lead {lead_id} not found")
                return False

            url = lead.target_url
            logger.info(f"Pipeline start: lead={lead_id} url={url}")

        # ── Phase 1: Scrape ────────────────────
        scrape_result = await self._scrape_phase(lead_id, url)
        if not scrape_result.success:
            return False

        # ── Phase 2: Audit ─────────────────────
        audit_result = await self._audit_phase(lead_id, scrape_result)
        if not audit_result.success:
            return False

        # ── Phase 3: Persist & Queue ───────────
        return await self._persist_phase(lead_id, scrape_result, audit_result)

    async def _scrape_phase(self, lead_id: int, url: str) -> ScrapeResult:
        async with get_async_session() as session:
            lead = await session.get(Lead, lead_id)
            lead.status = LeadStatus.SCRAPING
            await self._log_event(session, lead_id, "status_change", {"status": "scraping"})

        t0 = time.monotonic()
        async with PlaywrightScraper() as scraper:
            result = await scraper.scrape(url)
        duration_ms = int((time.monotonic() - t0) * 1000)

        async with get_async_session() as session:
            lead = await session.get(Lead, lead_id)
            if result.success:
                lead.status          = LeadStatus.SCRAPED
                lead.page_load_ms    = result.page_load_ms
                lead.raw_html        = (result.raw_html or "")[:50_000]  # cap at 50KB
                lead.page_title      = result.page_title
                lead.meta_description = result.meta_description
                lead.h1_headers      = result.h1_headers
                lead.screenshot_path = result.screenshot_path
                if result.company_name and not lead.company_name:
                    lead.company_name = result.company_name
            else:
                lead.status    = LeadStatus.FAILED
                lead.error_log = result.error
                lead.retry_count += 1

            await self._log_event(session, lead_id, "scrape_complete", {
                "success": result.success,
                "page_load_ms": result.page_load_ms,
                "error": result.error,
            }, duration_ms=duration_ms)

        return result

    async def _audit_phase(self, lead_id: int, scrape: ScrapeResult) -> AuditResult:
        async with get_async_session() as session:
            lead = await session.get(Lead, lead_id)
            lead.status = LeadStatus.AUDITING
            await self._log_event(session, lead_id, "status_change", {"status": "auditing"})

        t0 = time.monotonic()
        audit = await self.audit_agent.audit(scrape)
        duration_ms = int((time.monotonic() - t0) * 1000)

        async with get_async_session() as session:
            lead = await session.get(Lead, lead_id)
            if audit.success:
                lead.status       = LeadStatus.AUDITED
                lead.vision_bugs  = audit.vision_bugs
                lead.full_audit   = audit.to_dict()
                lead.pitch_subject = audit.email_subject
                lead.pitch_body    = audit.email_body
                if audit.company_name and not lead.company_name:
                    lead.company_name = audit.company_name
            else:
                lead.status    = LeadStatus.FAILED
                lead.error_log = audit.error

            await self._log_event(session, lead_id, "audit_complete", {
                "success": audit.success,
                "vision_tokens": audit.vision_tokens,
                "reasoning_tokens": audit.reasoning_tokens,
                "bugs_found": len(audit.vision_bugs),
                "error": audit.error,
            }, duration_ms=duration_ms)

        return audit

    async def _persist_phase(
        self,
        lead_id: int,
        scrape: ScrapeResult,
        audit: AuditResult,
    ) -> bool:
        async with get_async_session() as session:
            lead = await session.get(Lead, lead_id)
            lead.status = LeadStatus.PENDING_REVIEW
            await self._log_event(session, lead_id, "status_change", {"status": "pending_review"})
            logger.info(f"Pipeline complete: lead={lead_id} → PENDING_REVIEW")
        return True

    async def _log_event(
        self,
        session: AsyncSession,
        lead_id: int,
        event_type: str,
        payload: dict,
        duration_ms: Optional[int] = None,
        error: Optional[str] = None,
    ):
        event = AuditEvent(
            lead_id=lead_id,
            event_type=event_type,
            payload=payload,
            duration_ms=duration_ms,
            error=error,
            created_at=datetime.utcnow(),
        )
        session.add(event)

    # ── Batch Processing ───────────────────────

    async def process_batch(
        self,
        lead_ids: list[int],
        concurrency: int = 2,
    ) -> dict[int, bool]:
        """
        Process multiple leads concurrently with a semaphore.
        Returns dict of {lead_id: success}.
        """
        semaphore = asyncio.Semaphore(concurrency)
        results = {}

        async def _process_one(lid: int):
            async with semaphore:
                results[lid] = await self.process_lead(lid)

        await asyncio.gather(*[_process_one(lid) for lid in lead_ids])
        return results

    # ── URL Import ─────────────────────────────

    async def import_urls(self, urls: list[str]) -> list[int]:
        """
        Bulk import URLs into the DB as DISCOVERED leads.
        Returns list of created lead IDs.
        Skips duplicates.
        """
        lead_ids = []
        async with get_async_session() as session:
            existing = set(
                row[0] for row in
                (await session.execute(select(Lead.target_url))).all()
            )
            for url in urls:
                if not url.startswith("http"):
                    url = "https://" + url
                if url not in existing:
                    lead = Lead(
                        target_url=url,
                        status=LeadStatus.DISCOVERED,
                        created_at=datetime.utcnow(),
                        updated_at=datetime.utcnow(),
                    )
                    session.add(lead)
                    existing.add(url)

            await session.flush()

            # Re-query to get IDs
            result = await session.execute(
                select(Lead.id).where(Lead.target_url.in_(urls))
            )
            lead_ids = [row[0] for row in result.all()]

        logger.info(f"Imported {len(lead_ids)} new leads")
        return lead_ids
