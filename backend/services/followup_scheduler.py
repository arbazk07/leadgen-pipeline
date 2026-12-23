"""
Follow-Up Scheduler
────────────────────
Runs as a background job (cron or APScheduler).
Automatically identifies sent leads with no reply after N days
and generates + queues a follow-up email.

Can be triggered via:
  - APScheduler (built into the FastAPI app)
  - External cron: python scripts/run_followup.py
  - Celery beat task
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta

from sqlalchemy import select, and_

from backend.db.models import Lead, LeadStatus
from backend.db.session import get_async_session
from backend.services.llm_client import create_llm_client
from backend.services.smtp_rotator import SMTPRotator
from prompts.templates import FOLLOWUP_SYSTEM_PROMPT, build_followup_user_prompt

logger = logging.getLogger(__name__)

FOLLOWUP_DELAY_DAYS = int(__import__("os").getenv("FOLLOWUP_DELAY_DAYS", "4"))
MAX_FOLLOWUPS_PER_LEAD = 1  # single follow-up only to avoid spam flagging


class FollowUpScheduler:

    def __init__(self):
        self.llm = create_llm_client()
        self.rotator = SMTPRotator()

    async def run(self):
        """
        Find all eligible leads and send follow-ups.
        Call this daily via cron or scheduler.
        """
        eligible = await self._get_eligible_leads()
        logger.info(f"Follow-up scheduler: {len(eligible)} eligible leads")

        sent_count = 0
        for lead in eligible:
            try:
                success = await self._send_followup(lead)
                if success:
                    sent_count += 1
            except Exception as e:
                logger.error(f"Follow-up failed for lead {lead.id}: {e}")

        logger.info(f"Follow-up run complete: {sent_count}/{len(eligible)} sent")
        return sent_count

    async def _get_eligible_leads(self) -> list[Lead]:
        """
        Leads that:
        - Have status = SENT
        - Were sent more than FOLLOWUP_DELAY_DAYS ago
        - Have not received a reply
        - Have a contact email
        - Have not already been followed up (tracked via audit_events)
        """
        cutoff = datetime.utcnow() - timedelta(days=FOLLOWUP_DELAY_DAYS)

        async with get_async_session() as session:
            result = await session.execute(
                select(Lead).where(
                    and_(
                        Lead.status == LeadStatus.SENT,
                        Lead.sent_at <= cutoff,
                        Lead.reply_received == False,
                        Lead.contact_email != None,
                    )
                )
            )
            candidates = result.scalars().all()

            # Filter out leads that already have a follow-up event
            from backend.db.models import AuditEvent
            eligible = []
            for lead in candidates:
                followup_check = await session.execute(
                    select(AuditEvent).where(
                        and_(
                            AuditEvent.lead_id == lead.id,
                            AuditEvent.event_type == "followup_sent",
                        )
                    )
                )
                if not followup_check.scalar_one_or_none():
                    eligible.append(lead)

        return eligible

    async def _send_followup(self, lead: Lead) -> bool:
        # Generate follow-up body
        audit_data = lead.full_audit or {}
        primary_bug = audit_data.get("primary_bug", "the issues we spotted")
        follow_up_angle = audit_data.get("follow_up_angle", "worth a quick look?")

        response = await self.llm.chat(
            system_prompt=FOLLOWUP_SYSTEM_PROMPT,
            user_prompt=build_followup_user_prompt(
                company_name=lead.company_name or lead.target_url,
                primary_bug=primary_bug,
                original_subject=lead.pitch_subject or "",
                follow_up_angle=follow_up_angle,
            ),
            temperature=0.5,
            max_tokens=256,
        )

        followup_body = response.content.strip()
        followup_subject = f"Re: {lead.pitch_subject}" if lead.pitch_subject else "Quick follow-up"

        result = await self.rotator.send_email(
            lead_id=lead.id,
            to_address=lead.contact_email,
            subject=followup_subject,
            body_text=followup_body,
        )

        if result.success:
            async with get_async_session() as session:
                from backend.db.models import AuditEvent
                event = AuditEvent(
                    lead_id=lead.id,
                    event_type="followup_sent",
                    payload={"message_id": result.message_id, "subject": followup_subject},
                    created_at=datetime.utcnow(),
                )
                session.add(event)
            logger.info(f"Follow-up sent for lead {lead.id} to {lead.contact_email}")

        return result.success


# ── Standalone runner ────────────────────────

async def _main():
    import os
    from dotenv import load_dotenv
    load_dotenv()
    from backend.db.session import init_db
    await init_db()

    scheduler = FollowUpScheduler()
    count = await scheduler.run()
    print(f"Follow-ups sent: {count}")


if __name__ == "__main__":
    asyncio.run(_main())
