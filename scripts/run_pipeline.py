#!/usr/bin/env python3
"""
LeadGen CLI — Run the pipeline from the command line without the UI.

Usage:
    python scripts/run_pipeline.py --urls https://example.com https://another.com
    python scripts/run_pipeline.py --csv leads.csv
    python scripts/run_pipeline.py --seed-credentials   # add test SMTP credentials
    python scripts/run_pipeline.py --check-replies      # poll inboxes for replies
"""

import argparse
import asyncio
import csv
import logging
import os
import sys

# Allow running from project root
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv
load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s — %(message)s",
    datefmt="%H:%M:%S",
)

logger = logging.getLogger("cli")


async def cmd_run_urls(urls: list[str]):
    from backend.db.session import init_db
    from backend.agents.pipeline import PipelineOrchestrator

    await init_db()
    pipeline = PipelineOrchestrator()

    logger.info(f"Importing {len(urls)} URLs...")
    lead_ids = await pipeline.import_urls(urls)

    logger.info(f"Running pipeline for {len(lead_ids)} leads...")
    results = await pipeline.process_batch(lead_ids, concurrency=2)

    success = sum(1 for v in results.values() if v)
    logger.info(f"Pipeline complete: {success}/{len(lead_ids)} succeeded")

    # Show pending review
    from backend.db.session import get_async_session
    from backend.db.models import Lead, LeadStatus
    from sqlalchemy import select

    async with get_async_session() as session:
        pending = await session.execute(
            select(Lead).where(Lead.status == LeadStatus.PENDING_REVIEW)
        )
        leads = pending.scalars().all()
        if leads:
            print(f"\n{'─'*60}")
            print(f"✓ {len(leads)} leads ready for review in the dashboard")
            print(f"  Run: uvicorn backend.api.routes:app --reload")
            print(f"  Then open: http://localhost:3000")
            print(f"{'─'*60}")


async def cmd_run_csv(csv_path: str, url_col: str = "url"):
    urls = []
    with open(csv_path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        for row in reader:
            url = row.get(url_col) or row.get("URL") or row.get("website", "")
            if url.strip():
                urls.append(url.strip())

    if not urls:
        logger.error(f"No URLs found in column '{url_col}' of {csv_path}")
        sys.exit(1)

    logger.info(f"Found {len(urls)} URLs in {csv_path}")
    await cmd_run_urls(urls)


async def cmd_seed_credentials():
    """Add a sample SMTP credential to test the sending infrastructure."""
    from backend.db.session import init_db, get_async_session
    from backend.db.models import EmailCredential, EmailProvider

    await init_db()

    async with get_async_session() as session:
        cred = EmailCredential(
            label="test-inbox-01",
            email_address=os.getenv("TEST_EMAIL", "test@yourdomain.com"),
            display_name=os.getenv("TEST_FROM_NAME", "Alex from WebAgency"),
            provider=EmailProvider.SMTP_GENERIC,
            smtp_host=os.getenv("TEST_SMTP_HOST", "smtp.gmail.com"),
            smtp_port=int(os.getenv("TEST_SMTP_PORT", "587")),
            smtp_username=os.getenv("TEST_SMTP_USER", "test@yourdomain.com"),
            smtp_password=os.getenv("TEST_SMTP_PASS", "your_app_password"),
            use_tls=True,
            imap_host=os.getenv("TEST_IMAP_HOST", "imap.gmail.com"),
            imap_port=993,
            daily_limit=25,
            is_active=True,
            is_warmed_up=True,
        )
        session.add(cred)
    logger.info("Test credential seeded. Remember to set TEST_SMTP_* env vars.")


async def cmd_check_replies():
    from backend.db.session import init_db
    from backend.services.smtp_rotator import SMTPRotator

    await init_db()
    rotator = SMTPRotator()
    replied_ids = await rotator.check_replies()
    if replied_ids:
        logger.info(f"Found replies for lead IDs: {replied_ids}")
    else:
        logger.info("No new replies found")


def main():
    parser = argparse.ArgumentParser(description="LeadGen Pipeline CLI")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--urls", nargs="+", metavar="URL", help="URLs to process")
    group.add_argument("--csv", metavar="FILE", help="CSV file with URLs")
    group.add_argument("--seed-credentials", action="store_true")
    group.add_argument("--check-replies", action="store_true")

    parser.add_argument("--url-col", default="url", help="CSV column name for URLs")

    args = parser.parse_args()

    if args.urls:
        asyncio.run(cmd_run_urls(args.urls))
    elif args.csv:
        asyncio.run(cmd_run_csv(args.csv, args.url_col))
    elif args.seed_credentials:
        asyncio.run(cmd_seed_credentials())
    elif args.check_replies:
        asyncio.run(cmd_check_replies())


if __name__ == "__main__":
    main()
