"""Initial schema including leads, email credentials, audit events, target lists, and suppression list.

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-23
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0001_initial_schema"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "email_credentials",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("label", sa.String(length=255), nullable=False),
        sa.Column("email_address", sa.String(length=255), nullable=False, unique=True),
        sa.Column("display_name", sa.String(length=255), nullable=True),
        sa.Column("provider", sa.String(length=64), nullable=True),
        sa.Column("smtp_host", sa.String(length=255), nullable=True),
        sa.Column("smtp_port", sa.Integer(), nullable=True),
        sa.Column("smtp_username", sa.String(length=255), nullable=True),
        sa.Column("smtp_password", sa.Text(), nullable=True),
        sa.Column("use_tls", sa.Boolean(), nullable=True),
        sa.Column("imap_host", sa.String(length=255), nullable=True),
        sa.Column("imap_port", sa.Integer(), nullable=True),
        sa.Column("daily_limit", sa.Integer(), nullable=True),
        sa.Column("sent_today", sa.Integer(), nullable=True),
        sa.Column("last_reset_date", sa.DateTime(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=True),
        sa.Column("is_warmed_up", sa.Boolean(), nullable=True),
        sa.Column("reputation_score", sa.Float(), nullable=True),
        sa.Column("consecutive_failures", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("last_used_at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_email_credentials_is_active", "email_credentials", ["is_active"])

    op.create_table(
        "leads",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("company_name", sa.String(length=255), nullable=True),
        sa.Column("target_url", sa.String(length=2048), nullable=False, unique=True),
        sa.Column("contact_email", sa.String(length=255), nullable=True),
        sa.Column("contact_name", sa.String(length=255), nullable=True),
        sa.Column("industry", sa.String(length=128), nullable=True),
        sa.Column("raw_html", sa.Text(), nullable=True),
        sa.Column("page_title", sa.String(length=512), nullable=True),
        sa.Column("meta_description", sa.Text(), nullable=True),
        sa.Column("h1_headers", sa.JSON(), nullable=True),
        sa.Column("screenshot_path", sa.String(length=1024), nullable=True),
        sa.Column("page_load_ms", sa.Integer(), nullable=True),
        sa.Column("mobile_score", sa.Float(), nullable=True),
        sa.Column("vision_bugs", sa.JSON(), nullable=True),
        sa.Column("full_audit", sa.JSON(), nullable=True),
        sa.Column("pitch_subject", sa.String(length=512), nullable=True),
        sa.Column("pitch_body", sa.Text(), nullable=True),
        sa.Column("pitch_version", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(length=64), nullable=False),
        sa.Column("error_log", sa.Text(), nullable=True),
        sa.Column("retry_count", sa.Integer(), nullable=True),
        sa.Column("email_credential_id", sa.Integer(), sa.ForeignKey("email_credentials.id"), nullable=True),
        sa.Column("sent_at", sa.DateTime(), nullable=True),
        sa.Column("message_id", sa.String(length=512), nullable=True),
        sa.Column("open_tracked", sa.Boolean(), nullable=True),
        sa.Column("reply_received", sa.Boolean(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("reviewed_at", sa.DateTime(), nullable=True),
        sa.Column("approved_by", sa.String(length=128), nullable=True),
    )
    op.create_index("ix_leads_status", "leads", ["status"])
    op.create_index("ix_leads_status_created", "leads", ["status", "created_at"])

    op.create_table(
        "audit_events",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("lead_id", sa.Integer(), sa.ForeignKey("leads.id"), nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_audit_events_lead_id", "audit_events", ["lead_id"])

    op.create_table(
        "target_lists",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("source", sa.String(length=64), nullable=True),
        sa.Column("total_urls", sa.Integer(), nullable=True),
        sa.Column("processed", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("metadata", sa.JSON(), nullable=True),
    )

    op.create_table(
        "suppression_list",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("email_or_domain", sa.String(length=255), nullable=False, unique=True),
        sa.Column("reason", sa.String(length=128), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_suppression_email_or_domain", "suppression_list", ["email_or_domain"])


def downgrade() -> None:
    op.drop_table("suppression_list")
    op.drop_table("target_lists")
    op.drop_table("audit_events")
    op.drop_table("leads")
    op.drop_table("email_credentials")
