"""
Standalone cron/scheduler entrypoint for reply detection and automated follow-ups.

Usage:
    python scripts/run_followup.py
    python scripts/run_followup.py --check-replies-only
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

from dotenv import load_dotenv

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.db.session import init_db
from backend.services.followup_scheduler import FollowUpScheduler
from backend.services.smtp_rotator import SMTPRotator
from backend.utils.logging_config import configure_logging


async def main() -> int:
    load_dotenv()
    configure_logging()
    parser = argparse.ArgumentParser(description="Run IMAP reply checks and scheduled follow-ups")
    parser.add_argument("--check-replies-only", action="store_true", help="Only poll IMAP inboxes for replies")
    args = parser.parse_args()

    await init_db()
    rotator = SMTPRotator()
    replied = await rotator.check_replies()
    print(f"Replies detected: {len(replied)}")

    if not args.check_replies_only:
        scheduler = FollowUpScheduler()
        sent = await scheduler.run()
        print(f"Follow-ups sent: {sent}")

    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
