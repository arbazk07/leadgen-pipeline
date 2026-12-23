"""
FastAPI Backend — Main Application
───────────────────────────────────
All routes for:
- Lead management (CRUD, status updates)
- Pipeline control (import URLs, trigger processing)
- HITL actions (approve, regenerate, blacklist)
- Email credentials management
- Dashboard analytics
"""

from __future__ import annotations

import asyncio
import csv
import hmac
import io
import logging
import os
from datetime import datetime, date
from typing import Optional

from fastapi import FastAPI, Depends, Header, HTTPException, BackgroundTasks, UploadFile, File, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select, func, and_
from sqlalchemy.ext.asyncio import AsyncSession

from backend.agents.pipeline import PipelineOrchestrator
from backend.agents.auditor import create_audit_agent
from backend.db.models import Lead, LeadStatus, EmailCredential, AuditEvent, SuppressionEntry
from backend.db.session import db_session, init_db
from backend.services.smtp_rotator import SMTPRotator
from backend.utils.crypto import encrypt_password
from backend.utils.logging_config import configure_logging
from backend.utils.url_guard import UnsafeURLError, validate_scrape_url

logger = logging.getLogger(__name__)

# ─────────────────────────────────────────────
# APP SETUP
# ─────────────────────────────────────────────

app = FastAPI(
    title="LeadGen Pipeline API",
    description="AI-powered B2B lead generation and cold outreach system",
    version="1.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://localhost:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Shared singletons
_pipeline: Optional[PipelineOrchestrator] = None
_rotator: Optional[SMTPRotator] = None


def get_pipeline() -> PipelineOrchestrator:
    global _pipeline
    if not _pipeline:
        _pipeline = PipelineOrchestrator()
    return _pipeline


def get_rotator() -> SMTPRotator:
    global _rotator
    if not _rotator:
        _rotator = SMTPRotator()
    return _rotator


def require_api_key(
    authorization: Optional[str] = Header(default=None),
    x_api_key: Optional[str] = Header(default=None),
) -> None:
    """Enforce Bearer / X-API-Key authentication whenever API_AUTH_TOKEN is configured."""
    expected = os.getenv("API_AUTH_TOKEN", "").strip()
    if not expected:
        if os.getenv("ENVIRONMENT", "development").lower() == "production":
            raise HTTPException(status_code=503, detail="API_AUTH_TOKEN is not configured")
        return
    provided = ""
    if authorization and authorization.lower().startswith("bearer "):
        provided = authorization[7:].strip()
    elif x_api_key:
        provided = x_api_key.strip()
    if not provided or not hmac.compare_digest(provided, expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing API token",
            headers={"WWW-Authenticate": "Bearer"},
        )


@app.on_event("startup")
async def startup():
    configure_logging()
    await init_db()
    logger.info("Database initialized")


# ─────────────────────────────────────────────
# PYDANTIC SCHEMAS
# ─────────────────────────────────────────────

class LeadOut(BaseModel):
    id: int
    company_name: Optional[str]
    target_url: str
    contact_email: Optional[str]
    contact_name: Optional[str]
    status: str
    vision_bugs: Optional[list[str]]
    pitch_subject: Optional[str]
    pitch_body: Optional[str]
    pitch_version: int
    page_title: Optional[str]
    screenshot_path: Optional[str]
    full_audit: Optional[dict]
    created_at: datetime
    updated_at: datetime
    reviewed_at: Optional[datetime]

    model_config = ConfigDict(from_attributes=True)


class LeadUpdate(BaseModel):
    contact_email: Optional[str] = None
    contact_name: Optional[str] = None
    company_name: Optional[str] = None
    pitch_subject: Optional[str] = None
    pitch_body: Optional[str] = None


class URLImportRequest(BaseModel):
    urls: list[str]
    run_pipeline: bool = True  # immediately kick off scraping


class ApproveRequest(BaseModel):
    pitch_subject: Optional[str] = None  # allow final edit before send
    pitch_body: Optional[str] = None
    contact_email: str


class CredentialCreate(BaseModel):
    label: str
    email_address: str
    display_name: Optional[str] = None
    smtp_host: str
    smtp_port: int = 587
    smtp_username: str
    smtp_password: str
    use_tls: bool = True
    imap_host: Optional[str] = None
    imap_port: int = 993
    daily_limit: int = 25
    is_warmed_up: bool = False


class SuppressionCreate(BaseModel):
    email_or_domain: str
    reason: str = "opt_out"


class DashboardStats(BaseModel):
    total_leads: int
    by_status: dict[str, int]
    emails_sent_today: int
    inbox_capacity_remaining: int
    reply_rate: float
    avg_audit_score: Optional[float]


# ─────────────────────────────────────────────
# LEADS ROUTES
# ─────────────────────────────────────────────

@app.get("/api/leads", response_model=list[LeadOut], dependencies=[Depends(require_api_key)])
async def list_leads(
    status: Optional[str] = None,
    limit: int = 50,
    offset: int = 0,
    session: AsyncSession = Depends(db_session),
):
    query = select(Lead).order_by(Lead.created_at.desc()).limit(limit).offset(offset)
    if status:
        try:
            s = LeadStatus(status)
        except ValueError:
            raise HTTPException(400, f"Invalid status: {status}")
        query = query.where(Lead.status == s)

    result = await session.execute(query)
    return result.scalars().all()


@app.get("/api/leads/{lead_id}", response_model=LeadOut, dependencies=[Depends(require_api_key)])
async def get_lead(lead_id: int, session: AsyncSession = Depends(db_session)):
    lead = await session.get(Lead, lead_id)
    if not lead:
        raise HTTPException(404, "Lead not found")
    return lead


@app.patch("/api/leads/{lead_id}", response_model=LeadOut, dependencies=[Depends(require_api_key)])
async def update_lead(
    lead_id: int,
    body: LeadUpdate,
    session: AsyncSession = Depends(db_session),
):
    lead = await session.get(Lead, lead_id)
    if not lead:
        raise HTTPException(404, "Lead not found")

    for field, value in body.model_dump(exclude_unset=True).items():
        setattr(lead, field, value)
    lead.updated_at = datetime.utcnow()
    await session.flush()
    return lead


@app.delete("/api/leads/{lead_id}", dependencies=[Depends(require_api_key)])
async def blacklist_lead(
    lead_id: int,
    session: AsyncSession = Depends(db_session),
):
    lead = await session.get(Lead, lead_id)
    if not lead:
        raise HTTPException(404, "Lead not found")
    lead.status = LeadStatus.BLACKLISTED
    lead.updated_at = datetime.utcnow()
    await session.flush()
    return {"ok": True, "lead_id": lead_id, "status": "blacklisted"}


# ─────────────────────────────────────────────
# HITL ACTION ROUTES
# ─────────────────────────────────────────────

@app.post("/api/leads/{lead_id}/approve", dependencies=[Depends(require_api_key)])
async def approve_lead(
    lead_id: int,
    body: ApproveRequest,
    background_tasks: BackgroundTasks,
    session: AsyncSession = Depends(db_session),
):
    """
    Human approves the pitch. Updates email, queues for send.
    Actual SMTP send happens in background task to not block the UI.
    """
    lead = await session.get(Lead, lead_id)
    if not lead:
        raise HTTPException(404, "Lead not found")
    if lead.status not in (LeadStatus.PENDING_REVIEW, LeadStatus.AUDITED):
        raise HTTPException(400, f"Lead status must be pending_review, got: {lead.status}")

    # Save final approved versions
    lead.contact_email = body.contact_email
    if body.pitch_subject:
        lead.pitch_subject = body.pitch_subject
    if body.pitch_body:
        lead.pitch_body = body.pitch_body
    lead.status = LeadStatus.APPROVED
    lead.reviewed_at = datetime.utcnow()
    lead.updated_at = datetime.utcnow()
    await session.flush()

    # Queue send in background
    background_tasks.add_task(
        _send_approved_email,
        lead_id=lead_id,
        to_address=body.contact_email,
        subject=lead.pitch_subject,
        body=lead.pitch_body,
    )

    return {"ok": True, "lead_id": lead_id, "status": "approved_in_queue"}


async def _send_approved_email(lead_id: int, to_address: str, subject: str, body: str):
    rotator = get_rotator()
    result = await rotator.send_email(lead_id, to_address, subject, body)
    if not result.success:
        logger.error(f"Failed to send email for lead {lead_id}: {result.error}")
    else:
        logger.info(f"Email sent for lead {lead_id}: message_id={result.message_id}")


@app.post("/api/leads/{lead_id}/regenerate", dependencies=[Depends(require_api_key)])
async def regenerate_pitch(
    lead_id: int,
    background_tasks: BackgroundTasks,
    session: AsyncSession = Depends(db_session),
):
    """Re-run the AI audit and pitch generation for a lead."""
    lead = await session.get(Lead, lead_id)
    if not lead:
        raise HTTPException(404, "Lead not found")

    lead.status = LeadStatus.AUDITING
    lead.pitch_version = (lead.pitch_version or 1) + 1
    lead.updated_at = datetime.utcnow()
    await session.flush()

    background_tasks.add_task(_regenerate_background, lead_id)
    return {"ok": True, "lead_id": lead_id, "pitch_version": lead.pitch_version}


async def _regenerate_background(lead_id: int):
    pipeline = get_pipeline()
    try:
        # Re-run audit only (skip scraping if screenshot exists)
        from backend.db.session import get_async_session
        from backend.agents.scraper import ScrapeResult
        from pathlib import Path

        async with get_async_session() as session:
            lead = await session.get(Lead, lead_id)
            scrape = ScrapeResult(
                url=lead.target_url,
                success=True,
                page_title=lead.page_title,
                meta_description=lead.meta_description,
                h1_headers=lead.h1_headers or [],
                page_text=(lead.raw_html or "")[:3000],
                screenshot_path=lead.screenshot_path,
            )
            if lead.screenshot_path and Path(lead.screenshot_path).exists():
                scrape.screenshot_bytes = Path(lead.screenshot_path).read_bytes()

        audit = await pipeline.audit_agent.audit(scrape)

        async with get_async_session() as session:
            lead = await session.get(Lead, lead_id)
            if audit.success:
                lead.vision_bugs   = audit.vision_bugs
                lead.full_audit    = audit.to_dict()
                lead.pitch_subject = audit.email_subject
                lead.pitch_body    = audit.email_body
                lead.status        = LeadStatus.PENDING_REVIEW
            else:
                lead.status    = LeadStatus.FAILED
                lead.error_log = audit.error
    except Exception as e:
        logger.exception(f"Regeneration failed for lead {lead_id}: {e}")


# ─────────────────────────────────────────────
# PIPELINE CONTROL ROUTES
# ─────────────────────────────────────────────

@app.post("/api/pipeline/import", dependencies=[Depends(require_api_key)])
async def import_urls(
    body: URLImportRequest,
    background_tasks: BackgroundTasks,
):
    """Import URLs and optionally kick off the pipeline immediately."""
    validated: list[str] = []
    for raw in body.urls:
        try:
            validated.append(validate_scrape_url(raw, resolve_dns=False))
        except UnsafeURLError as e:
            raise HTTPException(400, f"Unsafe URL rejected: {e}")

    pipeline = get_pipeline()
    lead_ids = await pipeline.import_urls(validated)

    if body.run_pipeline:
        background_tasks.add_task(pipeline.process_batch, lead_ids, 2)
        return {"ok": True, "imported": len(lead_ids), "pipeline": "started", "lead_ids": lead_ids}

    return {"ok": True, "imported": len(lead_ids), "pipeline": "not_started", "lead_ids": lead_ids}


@app.post("/api/pipeline/import-csv", dependencies=[Depends(require_api_key)])
async def import_csv(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    url_column: str = "url",
    run_pipeline: bool = True,
):
    """Import URLs from a CSV file. Specify which column contains the URL."""
    content = await file.read()
    reader = csv.DictReader(io.StringIO(content.decode("utf-8-sig")))

    urls = []
    for row in reader:
        url = row.get(url_column) or row.get("URL") or row.get("website")
        if url:
            try:
                urls.append(validate_scrape_url(url.strip(), resolve_dns=False))
            except UnsafeURLError as e:
                raise HTTPException(400, f"Unsafe URL in CSV: {e}")

    if not urls:
        raise HTTPException(400, f"No URLs found in column '{url_column}'")

    pipeline = get_pipeline()
    lead_ids = await pipeline.import_urls(urls)

    if run_pipeline:
        background_tasks.add_task(pipeline.process_batch, lead_ids, 2)

    return {"ok": True, "imported": len(lead_ids), "lead_ids": lead_ids}


@app.post("/api/pipeline/run/{lead_id}", dependencies=[Depends(require_api_key)])
async def run_pipeline_for_lead(
    lead_id: int,
    background_tasks: BackgroundTasks,
):
    """Manually trigger the full pipeline for a specific lead."""
    background_tasks.add_task(get_pipeline().process_lead, lead_id)
    return {"ok": True, "lead_id": lead_id, "pipeline": "started"}


@app.post("/api/pipeline/check-replies", dependencies=[Depends(require_api_key)])
async def trigger_reply_check():
    """Poll active IMAP inboxes for replies to sent outreach emails."""
    replied_ids = await get_rotator().check_replies()
    return {"ok": True, "replied_lead_ids": replied_ids, "count": len(replied_ids)}


@app.post("/api/pipeline/followups", dependencies=[Depends(require_api_key)])
async def trigger_followups(background_tasks: BackgroundTasks):
    """Trigger the follow-up scheduler in the background."""
    from backend.services.followup_scheduler import FollowUpScheduler

    scheduler = FollowUpScheduler()
    background_tasks.add_task(scheduler.run)
    return {"ok": True, "followups": "started"}


# ─────────────────────────────────────────────
# SUPPRESSION / OPT-OUT ROUTES
# ─────────────────────────────────────────────

@app.get("/api/suppression", dependencies=[Depends(require_api_key)])
async def list_suppressions(session: AsyncSession = Depends(db_session)):
    result = await session.execute(select(SuppressionEntry).order_by(SuppressionEntry.id.desc()))
    entries = result.scalars().all()
    return [
        {
            "id": e.id,
            "email_or_domain": e.email_or_domain,
            "reason": e.reason,
            "created_at": e.created_at,
        }
        for e in entries
    ]


@app.post("/api/suppression", status_code=201, dependencies=[Depends(require_api_key)])
async def add_suppression(
    body: SuppressionCreate,
    session: AsyncSession = Depends(db_session),
):
    normalized = body.email_or_domain.strip().lower()
    if not normalized:
        raise HTTPException(400, "email_or_domain must not be empty")
    existing = await session.execute(
        select(SuppressionEntry).where(SuppressionEntry.email_or_domain == normalized)
    )
    if existing.scalar_one_or_none():
        return {"ok": True, "email_or_domain": normalized, "status": "already_suppressed"}
    entry = SuppressionEntry(email_or_domain=normalized, reason=body.reason)
    session.add(entry)
    await session.flush()
    return {"ok": True, "id": entry.id, "email_or_domain": normalized}


@app.delete("/api/suppression/{entry_id}", dependencies=[Depends(require_api_key)])
async def delete_suppression(
    entry_id: int,
    session: AsyncSession = Depends(db_session),
):
    entry = await session.get(SuppressionEntry, entry_id)
    if not entry:
        raise HTTPException(404, "Suppression entry not found")
    await session.delete(entry)
    await session.flush()
    return {"ok": True, "id": entry_id}


# ─────────────────────────────────────────────
# EMAIL CREDENTIALS ROUTES
# ─────────────────────────────────────────────

@app.get("/api/credentials", dependencies=[Depends(require_api_key)])
async def list_credentials(session: AsyncSession = Depends(db_session)):
    result = await session.execute(select(EmailCredential).order_by(EmailCredential.id))
    creds = result.scalars().all()
    return [
        {
            "id": c.id,
            "label": c.label,
            "email_address": c.email_address,
            "is_active": c.is_active,
            "is_warmed_up": c.is_warmed_up,
            "daily_limit": c.daily_limit,
            "sent_today": c.sent_today,
            "reputation_score": c.reputation_score,
            "last_used_at": c.last_used_at,
        }
        for c in creds
    ]


@app.post("/api/credentials", status_code=201, dependencies=[Depends(require_api_key)])
async def add_credential(
    body: CredentialCreate,
    session: AsyncSession = Depends(db_session),
):
    data = body.model_dump()
    data["smtp_password"] = encrypt_password(data["smtp_password"])
    cred = EmailCredential(**data)
    session.add(cred)
    await session.flush()
    return {"ok": True, "id": cred.id}


@app.patch("/api/credentials/{cred_id}/toggle", dependencies=[Depends(require_api_key)])
async def toggle_credential(
    cred_id: int,
    session: AsyncSession = Depends(db_session),
):
    cred = await session.get(EmailCredential, cred_id)
    if not cred:
        raise HTTPException(404, "Credential not found")
    cred.is_active = not cred.is_active
    await session.flush()
    return {"ok": True, "is_active": cred.is_active}


# ─────────────────────────────────────────────
# ANALYTICS ROUTES
# ─────────────────────────────────────────────

@app.get("/api/stats", response_model=DashboardStats, dependencies=[Depends(require_api_key)])
async def get_stats(session: AsyncSession = Depends(db_session)):
    total = (await session.execute(func.count(Lead.id))).scalar_one()

    status_rows = await session.execute(
        select(Lead.status, func.count(Lead.id)).group_by(Lead.status)
    )
    by_status = {
        (s.value if isinstance(s, LeadStatus) else str(s)): c
        for s, c in status_rows.all()
    }

    # Today's send count
    today = date.today()
    sent_today_result = await session.execute(
        select(func.coalesce(func.sum(EmailCredential.sent_today), 0))
    )
    sent_today = sent_today_result.scalar_one()

    # Remaining capacity
    capacity_result = await session.execute(
        select(
            func.coalesce(
                func.sum(EmailCredential.daily_limit - EmailCredential.sent_today), 0
            )
        ).where(
            and_(EmailCredential.is_active == True, EmailCredential.is_warmed_up == True)
        )
    )
    remaining_capacity = max(0, capacity_result.scalar_one())

    # Reply rate
    total_sent = by_status.get("sent", 0)
    replied = (await session.execute(
        select(func.count(Lead.id)).where(Lead.reply_received == True)
    )).scalar_one()
    reply_rate = (replied / total_sent * 100) if total_sent > 0 else 0.0

    return DashboardStats(
        total_leads=total,
        by_status=by_status,
        emails_sent_today=sent_today,
        inbox_capacity_remaining=remaining_capacity,
        reply_rate=round(reply_rate, 1),
        avg_audit_score=None,
    )


@app.get("/api/leads/{lead_id}/events", dependencies=[Depends(require_api_key)])
async def get_lead_events(
    lead_id: int,
    session: AsyncSession = Depends(db_session),
):
    result = await session.execute(
        select(AuditEvent)
        .where(AuditEvent.lead_id == lead_id)
        .order_by(AuditEvent.created_at.asc())
    )
    events = result.scalars().all()
    return [
        {
            "id": e.id,
            "event_type": e.event_type,
            "payload": e.payload,
            "error": e.error,
            "duration_ms": e.duration_ms,
            "created_at": e.created_at,
        }
        for e in events
    ]


# ─────────────────────────────────────────────
# HEALTH CHECK
# ─────────────────────────────────────────────

@app.get("/health")
async def health():
    return {"status": "ok", "timestamp": datetime.utcnow().isoformat()}
