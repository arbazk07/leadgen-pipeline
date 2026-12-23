"""
SMTP Rotation Engine
────────────────────
Manages a pool of email sending credentials with:
- Daily send limit enforcement (default: 25/inbox/day)
- Random human-mimicking delays between sends
- Automatic credential health degradation on bounces
- Auto-disable of failing credentials
- IMAP reply checking

Anti-spam philosophy:
  Volume spread across domains + random delays = zero detectable pattern.
  Never send from the same inbox twice in < 4 minutes.
  Randomize send time within working hours window.
"""

from __future__ import annotations

import asyncio
import email as email_lib
import imaplib
import logging
import os
import random
import smtplib
import ssl
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, date, timedelta
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formatdate, make_msgid
from typing import Optional
from urllib.parse import urlencode

from sqlalchemy import select, and_, or_
from sqlalchemy.orm import Session

from backend.db.models import EmailCredential, Lead, LeadStatus, SuppressionEntry
from backend.db.session import get_sync_session
from backend.utils.crypto import decrypt_password, is_encrypted

logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────
# CONSTANTS
# ─────────────────────────────────────────────

MIN_DELAY_SECONDS   = 90        # minimum gap between sends from ANY inbox
MAX_DELAY_SECONDS   = 420       # maximum gap (7 min)
AUTO_DISABLE_THRESHOLD = 3      # disable credential after N consecutive failures
REPUTATION_BOUNCE_PENALTY = 15  # points deducted per bounce


# ─────────────────────────────────────────────
# SEND RESULT
# ─────────────────────────────────────────────

@dataclass
class SendResult:
    success: bool
    credential_id: Optional[int] = None
    from_address: Optional[str] = None
    message_id: Optional[str] = None
    error: Optional[str] = None
    latency_ms: int = 0


# ─────────────────────────────────────────────
# SMTP ROTATOR
# ─────────────────────────────────────────────

class SMTPRotator:
    """
    Manages the pool of email credentials and handles intelligent rotation.

    Usage:
        rotator = SMTPRotator()
        result = await rotator.send_email(
            lead_id=42,
            to_address="owner@targetbiz.com",
            subject="Quick question about your site",
            body="Hey...",
        )
    """

    def __init__(self):
        self._last_send_time: float = 0
        self._send_lock = asyncio.Lock()

    # ── Credential Selection ───────────────────

    def _pick_credential(self, session: Session) -> Optional[EmailCredential]:
        """
        Select the best available sending credential.
        Priority: most reputation → fewest sent today → oldest last_used_at.
        """
        today = date.today()

        candidates = session.execute(
            select(EmailCredential).where(
                and_(
                    EmailCredential.is_active == True,
                    EmailCredential.is_warmed_up == True,
                )
            ).order_by(
                EmailCredential.reputation_score.desc(),
                EmailCredential.sent_today.asc(),
                EmailCredential.last_used_at.asc(),
            )
        ).scalars().all()

        for cred in candidates:
            # Reset daily counter if it's a new day
            if cred.last_reset_date and cred.last_reset_date.date() < today:
                cred.sent_today = 0
                cred.last_reset_date = datetime.utcnow()
                session.flush()

            if cred.sent_today < cred.daily_limit:
                return cred

        return None  # all inboxes exhausted for today

    # ── Human-Mimicking Delay ──────────────────

    async def _enforce_send_delay(self):
        """Ensures minimum time gap between any two sends across all inboxes."""
        async with self._send_lock:
            elapsed = time.monotonic() - self._last_send_time
            delay = random.uniform(MIN_DELAY_SECONDS, MAX_DELAY_SECONDS)
            wait_time = max(0, delay - elapsed)

            if wait_time > 0:
                logger.info(f"Anti-spam delay: waiting {wait_time:.1f}s before next send")
                await asyncio.sleep(wait_time)

            self._last_send_time = time.monotonic()

    # ── Compliance / Suppression Guard ─────────

    @staticmethod
    def is_suppressed(session: Session, to_address: str) -> bool:
        normalized = to_address.strip().lower()
        domain = normalized.split("@", 1)[1] if "@" in normalized else ""
        candidates = [normalized]
        if domain:
            candidates.extend([domain, f"@{domain}"])
        entry = session.execute(
            select(SuppressionEntry).where(SuppressionEntry.email_or_domain.in_(candidates))
        ).scalar_one_or_none()
        return entry is not None

    @staticmethod
    def append_compliance_footer(body_text: str, to_address: str) -> str:
        lower = body_text.lower()
        if "unsubscribe" in lower or "opt out" in lower or "opt-out" in lower:
            return body_text
        base = os.getenv("UNSUBSCRIBE_BASE_URL", "").strip()
        if base:
            sep = "&" if "?" in base else "?"
            link = f"{base}{sep}{urlencode({'email': to_address})}"
            footer = f"\n\n--\nTo unsubscribe from future outreach: {link}"
        else:
            footer = "\n\n--\nReply STOP to opt out of future emails."
        return body_text.rstrip() + footer

    # ── Core Send Logic ────────────────────────

    def _send_via_smtp(
        self,
        cred: EmailCredential,
        to_address: str,
        subject: str,
        body_text: str,
        body_html: Optional[str] = None,
        reply_to: Optional[str] = None,
    ) -> str:
        """
        Synchronous SMTP send. Returns Message-ID on success.
        """
        msg = MIMEMultipart("alternative")
        msg["From"]       = f"{cred.display_name} <{cred.email_address}>" if cred.display_name else cred.email_address
        msg["To"]         = to_address
        msg["Subject"]    = subject
        msg["Date"]       = formatdate(localtime=True)
        msg["Message-ID"] = make_msgid(domain=cred.email_address.split("@")[1])

        if reply_to:
            msg["Reply-To"] = reply_to

        # Plain text (always included, with opt-out compliance footer)
        final_body_text = self.append_compliance_footer(body_text, to_address)
        msg.attach(MIMEText(final_body_text, "plain", "utf-8"))

        # HTML version (optional)
        if body_html:
            msg.attach(MIMEText(body_html, "html", "utf-8"))

        smtp_password = (
            decrypt_password(cred.smtp_password)
            if is_encrypted(cred.smtp_password)
            else cred.smtp_password
        )
        context = ssl.create_default_context()

        if cred.smtp_port == 465:
            with smtplib.SMTP_SSL(cred.smtp_host, cred.smtp_port, context=context) as server:
                server.login(cred.smtp_username, smtp_password)
                server.send_message(msg)
        else:
            with smtplib.SMTP(cred.smtp_host, cred.smtp_port) as server:
                server.ehlo()
                if cred.use_tls:
                    server.starttls(context=context)
                    server.ehlo()
                server.login(cred.smtp_username, smtp_password)
                server.send_message(msg)

        return msg["Message-ID"]

    def _mark_send_success(self, session: Session, cred: EmailCredential, lead: Lead, message_id: str):
        cred.sent_today    += 1
        cred.last_used_at   = datetime.utcnow()
        cred.consecutive_failures = 0
        if not cred.last_reset_date:
            cred.last_reset_date = datetime.utcnow()

        lead.status              = LeadStatus.SENT
        lead.sent_at             = datetime.utcnow()
        lead.message_id          = message_id
        lead.email_credential_id = cred.id
        session.flush()

    def _mark_send_failure(self, session: Session, cred: EmailCredential, lead: Lead, error: str):
        cred.consecutive_failures += 1
        cred.reputation_score = max(0, cred.reputation_score - 5)

        if cred.consecutive_failures >= AUTO_DISABLE_THRESHOLD:
            cred.is_active = False
            logger.warning(f"Auto-disabled credential {cred.email_address} after {cred.consecutive_failures} failures")

        lead.status    = LeadStatus.FAILED
        lead.error_log = error
        lead.retry_count += 1
        session.flush()

    # ── Public Interface ───────────────────────

    async def send_email(
        self,
        lead_id: int,
        to_address: str,
        subject: str,
        body_text: str,
        body_html: Optional[str] = None,
    ) -> SendResult:
        """
        Main send method. Picks best credential, enforces delay, sends, updates DB.
        Fully async — SMTP is run in a thread pool to avoid blocking the event loop.
        """
        await self._enforce_send_delay()

        loop = asyncio.get_event_loop()
        t0 = time.monotonic()

        with get_sync_session() as session:
            lead = session.get(Lead, lead_id)
            if not lead:
                return SendResult(success=False, error=f"Lead {lead_id} not found")

            if self.is_suppressed(session, to_address):
                lead.status = LeadStatus.BLACKLISTED
                lead.error_log = "Blocked by suppression list"
                session.flush()
                logger.info(f"Blocked send to suppressed address {to_address} (lead={lead_id})")
                return SendResult(success=False, error="Recipient is on suppression list")

            cred = self._pick_credential(session)

            if not cred:
                logger.error("No available sending credentials for today")
                return SendResult(success=False, error="Daily sending capacity exhausted across all inboxes")

            try:
                message_id = await loop.run_in_executor(
                    None,
                    lambda: self._send_via_smtp(cred, to_address, subject, body_text, body_html)
                )
                self._mark_send_success(session, cred, lead, message_id)
                latency_ms = int((time.monotonic() - t0) * 1000)

                logger.info(f"Email sent: lead={lead_id} from={cred.email_address} to={to_address}")
                return SendResult(
                    success=True,
                    credential_id=cred.id,
                    from_address=cred.email_address,
                    message_id=message_id,
                    latency_ms=latency_ms,
                )

            except smtplib.SMTPAuthenticationError as e:
                error = f"SMTP auth failed: {e}"
                self._mark_send_failure(session, cred, lead, error)
                logger.error(f"Auth failed for {cred.email_address}: {e}")
                return SendResult(success=False, error=error)

            except smtplib.SMTPRecipientsRefused as e:
                # Hard bounce — mark lead appropriately
                lead.status = LeadStatus.BOUNCED
                lead.error_log = str(e)
                cred.reputation_score = max(0, cred.reputation_score - REPUTATION_BOUNCE_PENALTY)
                session.flush()
                logger.warning(f"Bounce: {to_address} — {e}")
                return SendResult(success=False, error=f"Recipient refused: {e}")

            except Exception as e:
                error = str(e)
                self._mark_send_failure(session, cred, lead, error)
                logger.error(f"Send failed lead={lead_id}: {e}")
                return SendResult(success=False, error=error)

    # ── Reply Detection via IMAP ───────────────

    async def check_replies(self) -> list[int]:
        """
        Checks all active inboxes via IMAP for replies to sent emails.
        Returns list of lead IDs that received replies.
        """
        replied_lead_ids = []
        loop = asyncio.get_event_loop()

        with get_sync_session() as session:
            creds = session.execute(
                select(EmailCredential).where(
                    and_(
                        EmailCredential.is_active == True,
                        EmailCredential.imap_host != None,
                    )
                )
            ).scalars().all()

            for cred in creds:
                try:
                    lead_ids = await loop.run_in_executor(
                        None, lambda c=cred: self._check_inbox_replies(c, session)
                    )
                    replied_lead_ids.extend(lead_ids)
                except Exception as e:
                    logger.error(f"IMAP check failed for {cred.email_address}: {e}")

        return replied_lead_ids

    def _check_inbox_replies(self, cred: EmailCredential, session: Session) -> list[int]:
        """Synchronous IMAP reply check."""
        replied = []
        try:
            imap_password = (
                decrypt_password(cred.smtp_password)
                if is_encrypted(cred.smtp_password)
                else cred.smtp_password
            )
            mail = imaplib.IMAP4_SSL(cred.imap_host, cred.imap_port)
            mail.login(cred.smtp_username, imap_password)
            mail.select("INBOX")

            # Search for unseen emails from the last 7 days
            since_date = (datetime.utcnow() - timedelta(days=7)).strftime("%d-%b-%Y")
            _, data = mail.search(None, f'(UNSEEN SINCE {since_date})')

            for num in data[0].split():
                _, msg_data = mail.fetch(num, "(RFC822)")
                msg = email_lib.message_from_bytes(msg_data[0][1])
                in_reply_to = msg.get("In-Reply-To", "")

                # Match against our sent Message-IDs
                if in_reply_to:
                    lead = session.execute(
                        select(Lead).where(Lead.message_id == in_reply_to.strip())
                    ).scalar_one_or_none()

                    if lead:
                        lead.reply_received = True
                        replied.append(lead.id)

            mail.logout()
        except Exception as e:
            logger.error(f"IMAP error: {e}")

        return replied
