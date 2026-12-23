"""
Playwright Async Scraper Agent
──────────────────────────────
Handles full-page scraping, screenshot capture, and clean text extraction.
Designed to be stealth-compatible and resilient to common bot-detection measures.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse

from backend.utils.url_guard import UnsafeURLError, validate_scrape_url

from playwright.async_api import (
    async_playwright,
    Browser,
    BrowserContext,
    Page,
    TimeoutError as PlaywrightTimeout,
    Error as PlaywrightError,
)

logger = logging.getLogger(__name__)

SCREENSHOTS_DIR = Path(os.getenv("SCREENSHOTS_DIR", "./data/screenshots"))
SCREENSHOTS_DIR.mkdir(parents=True, exist_ok=True)


# ─────────────────────────────────────────────
# OUTPUT DATACLASS
# ─────────────────────────────────────────────

@dataclass
class ScrapeResult:
    url: str
    success: bool
    company_name: Optional[str] = None
    page_title: Optional[str] = None
    meta_description: Optional[str] = None
    h1_headers: list[str] = None
    h2_headers: list[str] = None
    page_text: Optional[str] = None          # clean readable text
    raw_html: Optional[str] = None
    screenshot_path: Optional[str] = None
    screenshot_bytes: Optional[bytes] = None
    page_load_ms: Optional[int] = None
    has_contact_form: bool = False
    has_phone_number: bool = False
    has_booking_system: bool = False
    has_live_chat: bool = False
    has_ssl: bool = False
    error: Optional[str] = None

    def __post_init__(self):
        if self.h1_headers is None:
            self.h1_headers = []
        if self.h2_headers is None:
            self.h2_headers = []

    @property
    def domain(self) -> str:
        return urlparse(self.url).netloc


# ─────────────────────────────────────────────
# STEALTH USER AGENTS
# ─────────────────────────────────────────────

USER_AGENTS = [
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.4 Safari/605.1.15",
]

import random
def _random_ua() -> str:
    return random.choice(USER_AGENTS)


# ─────────────────────────────────────────────
# CORE SCRAPER
# ─────────────────────────────────────────────

class PlaywrightScraper:
    """
    Async scraper with stealth mode, full-page screenshots, and structured extraction.

    Use as async context manager:
        async with PlaywrightScraper() as scraper:
            result = await scraper.scrape("https://example.com")
    """

    def __init__(
        self,
        headless: bool = True,
        timeout_ms: int = 30_000,
        screenshot_full_page: bool = True,
        viewport_width: int = 1440,
        viewport_height: int = 900,
    ):
        self.headless = headless
        self.timeout_ms = timeout_ms
        self.screenshot_full_page = screenshot_full_page
        self.viewport = {"width": viewport_width, "height": viewport_height}
        self._playwright = None
        self._browser: Optional[Browser] = None

    async def __aenter__(self) -> "PlaywrightScraper":
        self._playwright = await async_playwright().start()
        self._browser = await self._playwright.chromium.launch(
            headless=self.headless,
            args=[
                "--no-sandbox",
                "--disable-blink-features=AutomationControlled",
            ],
        )
        logger.info("Playwright browser launched")
        return self

    async def __aexit__(self, *args):
        if self._browser:
            await self._browser.close()
        if self._playwright:
            await self._playwright.stop()
        logger.info("Playwright browser closed")

    async def _create_context(self) -> BrowserContext:
        context = await self._browser.new_context(
            viewport=self.viewport,
            user_agent=_random_ua(),
            locale="en-US",
            timezone_id="America/New_York",
            # Mask automation signals
            extra_http_headers={
                "Accept-Language": "en-US,en;q=0.9",
                "Accept-Encoding": "gzip, deflate, br",
            },
        )
        # Mask navigator.webdriver
        await context.add_init_script("""
            Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
            Object.defineProperty(navigator, 'plugins', { get: () => [1, 2, 3] });
            window.chrome = { runtime: {} };
        """)
        return context

    async def scrape(self, url: str) -> ScrapeResult:
        """
        Main scrape entrypoint. Returns a fully populated ScrapeResult.
        """
        try:
            url = validate_scrape_url(url)
        except UnsafeURLError as e:
            logger.warning(f"Blocked unsafe scrape URL {url!r}: {e}")
            return ScrapeResult(url=url, success=False, error=f"Blocked unsafe URL: {e}")

        result = ScrapeResult(url=url, success=False)

        context = await self._create_context()
        page: Page = await context.new_page()

        try:
            t0 = time.monotonic()

            # Block unnecessary resources for speed
            await page.route("**/*.{woff,woff2,ttf,otf}", lambda r: r.abort())
            await page.route("**/(analytics|tracking|ads)/**", lambda r: r.abort())

            response = await page.goto(
                url,
                timeout=self.timeout_ms,
                wait_until="domcontentloaded",
            )

            # Wait for main content
            try:
                await page.wait_for_load_state("networkidle", timeout=8000)
            except PlaywrightTimeout:
                pass  # networkidle is optional — we continue

            result.page_load_ms = int((time.monotonic() - t0) * 1000)
            result.has_ssl = url.startswith("https://")

            # ── Extract metadata ───────────────────────
            result.page_title = await page.title()
            result.meta_description = await page.evaluate("""
                () => {
                    const m = document.querySelector('meta[name="description"]');
                    return m ? m.getAttribute('content') : null;
                }
            """)

            # ── Extract headers ────────────────────────
            result.h1_headers = await page.evaluate("""
                () => Array.from(document.querySelectorAll('h1')).map(el => el.innerText.trim()).filter(Boolean)
            """)
            result.h2_headers = await page.evaluate("""
                () => Array.from(document.querySelectorAll('h2')).map(el => el.innerText.trim()).filter(Boolean)
            """)

            # ── Extract clean text ─────────────────────
            result.page_text = await page.evaluate("""
                () => {
                    // Remove script/style/nav/footer noise
                    const remove = document.querySelectorAll('script,style,nav,footer,noscript,iframe,svg');
                    remove.forEach(el => el.remove());
                    return document.body ? document.body.innerText.replace(/\\s+/g, ' ').trim() : '';
                }
            """)

            # ── Raw HTML (truncated for DB storage) ───
            result.raw_html = await page.content()

            # ── Feature detection ──────────────────────
            result.has_contact_form = await page.evaluate("""
                () => !!document.querySelector('form, [class*="contact"], [id*="contact"]')
            """)
            result.has_phone_number = bool(
                re.search(r'\+?[\d\s\-().]{10,}', result.page_text or "")
            )
            result.has_booking_system = await page.evaluate("""
                () => {
                    const text = document.body.innerText.toLowerCase();
                    return text.includes('book') || text.includes('appointment') ||
                           text.includes('schedule') || text.includes('calendly') ||
                           !!document.querySelector('[class*="booking"], [class*="calendar"]');
                }
            """)
            result.has_live_chat = await page.evaluate("""
                () => !!document.querySelector('[class*="chat"], [id*="chat"], [class*="intercom"]')
            """)

            # ── Company name inference ─────────────────
            og_site_name = await page.evaluate("""
                () => {
                    const m = document.querySelector('meta[property="og:site_name"]');
                    return m ? m.getAttribute('content') : null;
                }
            """)
            result.company_name = og_site_name or (result.page_title or "").split(" – ")[0].split(" | ")[0].strip()

            # ── Screenshot ────────────────────────────
            screenshot_bytes = await page.screenshot(
                full_page=self.screenshot_full_page,
                type="png",
            )
            result.screenshot_bytes = screenshot_bytes

            # Save to disk
            url_hash = hashlib.md5(url.encode()).hexdigest()[:10]
            screenshot_path = SCREENSHOTS_DIR / f"{url_hash}.png"
            screenshot_path.write_bytes(screenshot_bytes)
            result.screenshot_path = str(screenshot_path)

            result.success = True
            logger.info(f"Scrape OK: {url} in {result.page_load_ms}ms")

        except PlaywrightTimeout as e:
            result.error = f"Timeout after {self.timeout_ms}ms: {e}"
            logger.warning(f"Scrape timeout: {url} — {e}")
        except PlaywrightError as e:
            result.error = f"Playwright error: {e}"
            logger.error(f"Scrape error: {url} — {e}")
        except Exception as e:
            result.error = f"Unexpected error: {e}"
            logger.exception(f"Scrape unexpected error: {url}")
        finally:
            await page.close()
            await context.close()

        return result


# ─────────────────────────────────────────────
# BATCH SCRAPER  (concurrent with semaphore)
# ─────────────────────────────────────────────

async def scrape_batch(
    urls: list[str],
    concurrency: int = 3,
    delay_between_ms: tuple[int, int] = (1500, 4000),
) -> list[ScrapeResult]:
    """
    Scrape multiple URLs concurrently with a semaphore to cap parallelism.
    Random delay between requests to avoid triggering bot detection.
    """
    semaphore = asyncio.Semaphore(concurrency)

    async def _scrape_one(scraper: PlaywrightScraper, url: str) -> ScrapeResult:
        async with semaphore:
            result = await scraper.scrape(url)
            delay = random.uniform(delay_between_ms[0], delay_between_ms[1]) / 1000
            await asyncio.sleep(delay)
            return result

    async with PlaywrightScraper() as scraper:
        tasks = [_scrape_one(scraper, url) for url in urls]
        results = await asyncio.gather(*tasks, return_exceptions=True)

    # Convert exceptions to failed results
    clean_results = []
    for url, r in zip(urls, results):
        if isinstance(r, Exception):
            clean_results.append(ScrapeResult(url=url, success=False, error=str(r)))
        else:
            clean_results.append(r)

    return clean_results
