"""
Production-grade SQLAlchemy models for the LeadGen pipeline.
Supports PostgreSQL (prod) and SQLite (dev/test) via the same schema.
"""

from __future__ import annotations

import enum
from datetime import datetime
from typing import Optional

from sqlalchemy import (
    Boolean, Column, DateTime, Enum, ForeignKey,
    Integer, String, Text, Float, JSON, UniqueConstraint,
    Index, func
)
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import relationship

Base = declarative_base()


# ─────────────────────────────────────────────
# ENUMS
# ─────────────────────────────────────────────

class LeadStatus(str, enum.Enum):
    """Tracks a lead through the full pipeline lifecycle."""
    DISCOVERED   = "discovered"        # URL added to target list
    SCRAPING     = "scraping"          # Playwright actively scraping
    SCRAPED      = "scraped"           # Raw HTML + screenshot collected
    AUDITING     = "auditing"          # Vision + Reasoning LLM processing
    AUDITED      = "audited"           # Bugs identified, pitch drafted
    PENDING_REVIEW = "pending_review"  # Sitting in HITL dashboard
    APPROVED     = "approved_in_queue" # Human approved, queued to send
    SENT         = "sent"              # Email delivered
    BOUNCED      = "bounced"           # SMTP delivery failed
    BLACKLISTED  = "blacklisted"       # Human discarded / do not contact
    FAILED       = "failed"            # Pipeline error


class EmailProvider(str, enum.Enum):
    SMTP_GENERIC = "smtp_generic"
    GOOGLE_WORKSPACE = "google_workspace"
    MICROSOFT_365 = "microsoft_365"
    SENDGRID = "sendgrid"
    MAILGUN = "mailgun"


# ─────────────────────────────────────────────
# LEADS TABLE  (core entity)
# ─────────────────────────────────────────────

class Lead(Base):
    __tablename__ = "leads"

    id              = Column(Integer, primary_key=True, autoincrement=True)
    company_name    = Column(String(255), nullable=True)
    target_url      = Column(String(2048), nullable=False, unique=True)
    contact_email   = Column(String(255), nullable=True)
    contact_name    = Column(String(255), nullable=True)
    industry        = Column(String(128), nullable=True)

    # ── Scrape data ──────────────────────────
    raw_html        = Column(Text,   nullable=True)
    page_title      = Column(String(512), nullable=True)
    meta_description = Column(Text,  nullable=True)
    h1_headers      = Column(JSON,   nullable=True)   # list[str]
    screenshot_path = Column(String(1024), nullable=True)
    page_load_ms    = Column(Integer, nullable=True)
    mobile_score    = Column(Float,  nullable=True)   # 0–100 Lighthouse

    # ── Audit results ─────────────────────────
    vision_bugs     = Column(JSON,   nullable=True)   # list[str], max 3
    full_audit      = Column(JSON,   nullable=True)   # structured audit dict
    pitch_subject   = Column(String(512), nullable=True)
    pitch_body      = Column(Text,   nullable=True)
    pitch_version   = Column(Integer, default=1)      # increments on regen

    # ── Pipeline state ────────────────────────
    status          = Column(Enum(LeadStatus), default=LeadStatus.DISCOVERED, nullable=False, index=True)
    error_log       = Column(Text,   nullable=True)
    retry_count     = Column(Integer, default=0)

    # ── Email delivery ────────────────────────
    email_credential_id = Column(Integer, ForeignKey("email_credentials.id"), nullable=True)
    sent_at         = Column(DateTime, nullable=True)
    message_id      = Column(String(512), nullable=True)   # SMTP Message-ID header
    open_tracked    = Column(Boolean, default=False)
    reply_received  = Column(Boolean, default=False)

    # ── Timestamps ────────────────────────────
    created_at      = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at      = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)
    reviewed_at     = Column(DateTime, nullable=True)
    approved_by     = Column(String(128), nullable=True)  # operator username

    # ── Relationships ─────────────────────────
    credential      = relationship("EmailCredential", back_populates="leads")
    audit_events    = relationship("AuditEvent", back_populates="lead", cascade="all, delete-orphan")

    __table_args__ = (
        Index("ix_leads_status_created", "status", "created_at"),
    )

    def __repr__(self) -> str:
        return f"<Lead id={self.id} url={self.target_url!r} status={self.status}>"


# ─────────────────────────────────────────────
# EMAIL CREDENTIALS TABLE  (rotation pool)
# ─────────────────────────────────────────────

class EmailCredential(Base):
    __tablename__ = "email_credentials"

    id              = Column(Integer, primary_key=True, autoincrement=True)
    label           = Column(String(255), nullable=False)           # e.g. "outreach-01@agency-services.io"
    email_address   = Column(String(255), nullable=False, unique=True)
    display_name    = Column(String(255), nullable=True)            # "From" display name

    provider        = Column(Enum(EmailProvider), default=EmailProvider.SMTP_GENERIC)

    # ── SMTP ──────────────────────────────────
    smtp_host       = Column(String(255), nullable=True)
    smtp_port       = Column(Integer,    default=587)
    smtp_username   = Column(String(255), nullable=True)
    smtp_password   = Column(Text,       nullable=True)  # encrypted at rest (see services/crypto.py)
    use_tls         = Column(Boolean,    default=True)

    # ── IMAP (for reply detection) ─────────────
    imap_host       = Column(String(255), nullable=True)
    imap_port       = Column(Integer,    default=993)

    # ── Sending limits ────────────────────────
    daily_limit     = Column(Integer, default=25)       # max per calendar day
    sent_today      = Column(Integer, default=0)
    last_reset_date = Column(DateTime, nullable=True)   # date daily counter was zeroed

    # ── Health ────────────────────────────────
    is_active       = Column(Boolean, default=True, index=True)
    is_warmed_up    = Column(Boolean, default=False)    # domain warming complete
    reputation_score = Column(Float,  default=100.0)   # 0–100, degrades on bounces
    consecutive_failures = Column(Integer, default=0)  # auto-disable at threshold

    # ── Timestamps ────────────────────────────
    created_at      = Column(DateTime, default=datetime.utcnow)
    last_used_at    = Column(DateTime, nullable=True)

    # ── Relationships ─────────────────────────
    leads           = relationship("Lead", back_populates="credential")

    def __repr__(self) -> str:
        return f"<EmailCredential {self.email_address!r} sent_today={self.sent_today}/{self.daily_limit}>"

    @property
    def has_capacity(self) -> bool:
        return self.is_active and self.is_warmed_up and (self.sent_today < self.daily_limit)


# ─────────────────────────────────────────────
# AUDIT EVENTS TABLE  (immutable event log)
# ─────────────────────────────────────────────

class AuditEvent(Base):
    """
    Immutable append-only event log per lead.
    Useful for debugging pipeline failures and building analytics.
    """
    __tablename__ = "audit_events"

    id          = Column(Integer, primary_key=True, autoincrement=True)
    lead_id     = Column(Integer, ForeignKey("leads.id"), nullable=False, index=True)
    event_type  = Column(String(64), nullable=False)   # e.g. "status_change", "llm_call", "smtp_send"
    payload     = Column(JSON,  nullable=True)
    error       = Column(Text,  nullable=True)
    duration_ms = Column(Integer, nullable=True)
    created_at  = Column(DateTime, default=datetime.utcnow, nullable=False)

    lead        = relationship("Lead", back_populates="audit_events")


# ─────────────────────────────────────────────
# TARGET LISTS TABLE  (bulk import source)
# ─────────────────────────────────────────────

class TargetList(Base):
    """Tracks imported CSV / Apollo / manual URL batches."""
    __tablename__ = "target_lists"

    id          = Column(Integer, primary_key=True, autoincrement=True)
    name        = Column(String(255), nullable=False)
    source      = Column(String(64), nullable=True)    # "csv", "apollo", "manual", "webhook"
    total_urls  = Column(Integer, default=0)
    processed   = Column(Integer, default=0)
    created_at  = Column(DateTime, default=datetime.utcnow)
    metadata_   = Column("metadata", JSON, nullable=True)


# ─────────────────────────────────────────────
# SUPPRESSION LIST TABLE  (opt-out / compliance)
# ─────────────────────────────────────────────

class SuppressionEntry(Base):
    """Stores opted-out email addresses or @domain patterns blocked before any send."""
    __tablename__ = "suppression_list"

    id              = Column(Integer, primary_key=True, autoincrement=True)
    email_or_domain = Column(String(255), nullable=False, unique=True, index=True)
    reason          = Column(String(128), default="opt_out", nullable=False)
    created_at      = Column(DateTime, default=datetime.utcnow, nullable=False)
