# LeadGen Pipeline - AI-Powered B2B Cold Outreach System

A fully autonomous agent pipeline that scrapes target websites, runs a dual-LLM
audit (Vision + Reasoning), generates hyper-personalized cold emails, and routes
them through a human-in-the-loop review dashboard before sending via a distributed
multi-inbox SMTP rotator.

Built to land clients for your agency **and** to be packaged and sold as a product.

---

## Architecture

```
┌─────────────────────────────────────────────────────────────────────┐
│                         INPUT LAYER                                  │
│                                                                       │
│   CSV Upload ──┐                                                      │
│   URL Paste  ──┼──► PipelineOrchestrator.import_urls()               │
│   API POST   ──┘         (deduplicates, stores as DISCOVERED)        │
└───────────────────────────────┬─────────────────────────────────────-┘
                                │
                                ▼
┌─────────────────────────────────────────────────────────────────────┐
│                       SCRAPE AGENT                                    │
│                                                                       │
│   Playwright (Async, Stealth Mode)                                    │
│   ├── Full-page screenshot (PNG)                                      │
│   ├── HTML extraction → clean page text                               │
│   ├── Meta tags: title, description, OG site name                    │
│   ├── H1/H2 header extraction                                         │
│   ├── Feature flags: contact form, phone, booking, live chat         │
│   └── Anti-bot: rotated UA, navigator.webdriver masked               │
│                                                                       │
│   Status: DISCOVERED → SCRAPING → SCRAPED                            │
└───────────────────────────────┬─────────────────────────────────────-┘
                                │
                         ┌──────┴──────┐
                         │             │
                         ▼             ▼
┌────────────────────┐  ┌────────────────────────────────────────────┐
│   VISION PASS      │  │            REASONING PASS                   │
│                    │  │                                              │
│  Fast multimodal   │  │  Primary text LLM (pluggable provider)      │
│  model (cheap):    │  │                                              │
│  - GPT-4o mini     │  │  Input:                                      │
│  - Gemini Flash    │  │  ├── Page text/HTML excerpt (1500 chars)    │
│  - Llava           │  │  ├── Vision bugs list (2–3 items)           │
│                    │  │  ├── Title, meta, H1 headers                │
│  Input: screenshot │  │  └── Feature flags (has_booking, etc.)      │
│  Output: 2–3 bugs  │  │                                              │
│  as plain text     │  │  System prompt: cached (static prefix)      │
│                    │  │  User prompt:   dynamic (scrape data)       │
└────────┬───────────┘  │                                              │
         │              │  Output (JSON):                              │
         └──────────────►  ├── company_name, industry                 │
                        │  ├── primary_bug (the hook)                 │
                        │  ├── missing_revenue_driver                 │
                        │  ├── audit_score {tech, conversion, mobile} │
                        │  ├── email_subject                          │
                        │  ├── email_body (120–180 words)             │
                        │  └── follow_up_angle                        │
                        └──────────────────┬─────────────────────────-┘
                                           │
                                           ▼ Status: AUDITING → AUDITED
┌─────────────────────────────────────────────────────────────────────┐
│                    HITL DASHBOARD  (FastAPI + React)                  │
│                                                                       │
│   Lead Queue ──► Select Lead ──► Review Panel                        │
│                                                                       │
│   ┌──────────────────────────────────────────────────────────┐       │
│   │  Company Name + URL                          Status badge │       │
│   │  Audit Scores: [Technical 42] [Conversion 31] [Mobile 28]│       │
│   │  ⚠ Vision Bugs:                                          │       │
│   │    1. Hero CTA button below fold on mobile               │       │
│   │    2. No trust signals (reviews/address/phone) visible   │       │
│   │    3. Page speed: blank white screen for 4.2s on 3G      │       │
│   │  Contact Email: [owner@targetbiz.com          ]          │       │
│   │  Subject:       [Quick question about your site]         │       │
│   │  Body:          [editable textarea, word count]          │       │
│   │                                                           │       │
│   │  [✓ Approve & Queue]  [⟳ Regenerate]  [✕ Blacklist]     │       │
│   └──────────────────────────────────────────────────────────┘       │
│                                                                       │
│   Status: PENDING_REVIEW → (human action)                            │
└────────────────────────────┬────────────────────────────────────────-┘
                             │  APPROVED
                             ▼
┌─────────────────────────────────────────────────────────────────────┐
│                    SMTP ROTATION ENGINE                               │
│                                                                       │
│   Credential Pool (DB table: email_credentials)                      │
│   ├── outreach-01@agency-services.io  [12/25 sent today]            │
│   ├── outreach-02@agencytools.io      [8/25 sent today]             │
│   └── outreach-03@webdevpro.io        [0/25 sent today]  ← picked   │
│                                                                       │
│   Send logic:                                                         │
│   ├── Pick: highest reputation + most remaining capacity             │
│   ├── Delay: random 90–420s between sends (human mimicry)           │
│   ├── Send: SMTP with TLS, proper headers, Message-ID               │
│   ├── Track: sent_today counter, last_used_at, message_id           │
│   └── Health: auto-disable after 3 consecutive failures             │
│                                                                       │
│   Status: APPROVED → SENT / BOUNCED / FAILED                        │
└────────────────────────────┬────────────────────────────────────────-┘
                             │  4 days, no reply
                             ▼
┌─────────────────────────────────────────────────────────────────────┐
│                    FOLLOW-UP SCHEDULER                                │
│                                                                       │
│   Daily cron → finds SENT leads with no reply after N days          │
│   Generates a short (60-word) follow-up via LLM                      │
│   Different angle from first email (question, stat, quick win)       │
│   Sends via same SMTP rotator                                         │
│   Logs followup_sent event (max 1 follow-up per lead)               │
└─────────────────────────────────────────────────────────────────────┘

                         IMAP REPLY DETECTION
                         ─────────────────────
                         Polls inbox UNSEEN emails
                         Matches In-Reply-To header
                         to our sent Message-IDs
                         Sets lead.reply_received = True
```

---

## Stack

| Layer         | Tech                                                                  |
| ------------- | --------------------------------------------------------------------- |
| Scraper       | Playwright (async, stealth)                                           |
| Vision LLM    | GPT-4o mini / Gemini Flash / Llava (pluggable)                        |
| Reasoning LLM | Any OpenAI-compatible API (OpenAI, Anthropic, Groq, Together, Ollama) |
| Backend API   | FastAPI + SQLAlchemy (async)                                          |
| Database      | PostgreSQL (prod) / SQLite (dev)                                      |
| Frontend      | React + Vite + Tailwind + TanStack Query                              |
| Email         | stdlib smtplib + imaplib (no SaaS dependency)                         |
| Resilience    | tenacity (exponential backoff)                                        |
| Deploy        | Docker Compose                                                        |

---

## Quick Start

### 1. Clone & configure

```bash
git clone <your-repo>
cd leadgen
cp .env.example .env
# Edit .env — set LLM_PROVIDER and LLM_API_KEY at minimum
```

### 2. Run with Docker (recommended)

```bash
docker compose up --build
```

- Dashboard: http://localhost:3000
- API docs: http://localhost:8000/docs

### 3. Run locally (dev)

```bash
# Backend
pip install -r requirements.txt
playwright install chromium
uvicorn backend.api.routes:app --reload --port 8000

# Frontend (separate terminal)
cd frontend
npm install
npm run dev
```

---

## LLM Provider Setup

Set these in `.env`. The system works with any OpenAI-compatible endpoint.

### OpenAI

```env
LLM_PROVIDER=openai
LLM_API_KEY=sk-...
LLM_DEFAULT_MODEL=gpt-4o-mini
```

### Anthropic Claude (via OpenAI compat)

```env
LLM_PROVIDER=anthropic
LLM_API_KEY=sk-ant-...
LLM_DEFAULT_MODEL=claude-sonnet-4-6
```

### Groq (fastest, very cheap)

```env
LLM_PROVIDER=groq
LLM_API_KEY=gsk_...
LLM_DEFAULT_MODEL=llama-3.3-70b-versatile
VISION_MODEL=llama-3.2-11b-vision-preview
```

### Local Ollama (fully offline)

```bash
ollama pull llama3.1:70b
ollama pull llava:34b
```

```env
LLM_PROVIDER=ollama
LLM_BASE_URL=http://localhost:11434/v1
LLM_DEFAULT_MODEL=llama3.1:70b
VISION_MODEL=llava:34b
```

### Cost optimization tip

Use a cheap vision model (GPT-4o mini / Groq Llama-Vision) for the screenshot pass
and a stronger reasoning model (Claude Sonnet / GPT-4o) for the pitch generation.
Set `VISION_PROVIDER` and `VISION_MODEL` separately to mix providers.

---

## Adding Sending Inboxes

### Via Dashboard

Go to **Inboxes** → **+ Add Inbox** → fill in SMTP details.

### Via CLI

```bash
# Set TEST_SMTP_* vars in .env, then:
python scripts/run_pipeline.py --seed-credentials
```

### Domain setup checklist (per outreach domain)

- [ ] Buy a lookalike domain (e.g., `agency-services.io`, `webdevpro.io`)
- [ ] Set up Google Workspace or Zoho mailbox
- [ ] Configure SPF, DKIM, DMARC records
- [ ] Warm up for 2–3 weeks (10 → 25 emails/day ramp)
- [ ] Mark `is_warmed_up = True` in the dashboard

---

## Running the Pipeline

### Via dashboard

1. Go to **Pipeline** tab
2. Paste target URLs or upload CSV
3. Click **Import & Run Pipeline**
4. Wait 30–90s per lead
5. Review in **Lead Queue** → **pending review** filter

### Via CLI

```bash
# Single or multiple URLs
python scripts/run_pipeline.py --urls https://targetbiz.com https://another.com

# From CSV (must have a 'url' column)
python scripts/run_pipeline.py --csv my_leads.csv

# Check for replies across all inboxes
python scripts/run_pipeline.py --check-replies
```

### Follow-up emails (cron)

```bash
# Add to crontab to run daily at 9am:
0 9 * * * cd /path/to/leadgen && python backend/services/followup_scheduler.py
```

---

## Project Structure

```
leadgen/
├── backend/
│   ├── api/
│   │   └── routes.py          ← FastAPI endpoints (all routes)
│   ├── agents/
│   │   ├── scraper.py         ← Playwright scraper
│   │   ├── auditor.py         ← Dual-LLM audit agent
│   │   └── pipeline.py        ← Orchestrator (ties everything together)
│   ├── db/
│   │   ├── models.py          ← SQLAlchemy models (Lead, EmailCredential, etc.)
│   │   └── session.py         ← DB engine factory & session management
│   ├── services/
│   │   ├── llm_client.py      ← Pluggable LLM client (all providers)
│   │   ├── smtp_rotator.py    ← SMTP rotation & send engine
│   │   ├── followup_scheduler.py ← Auto follow-up job
│   │   └── crypto.py         ← Password encryption at rest (not shown but referenced)
│   └── utils/
│       └── crypto.py          ← Fernet encryption for SMTP passwords
├── frontend/
│   └── src/
│       ├── App.jsx            ← Root + routing
│       ├── api/client.js      ← API client (all fetch calls)
│       ├── components/
│       │   └── Sidebar.jsx    ← Navigation sidebar
│       └── pages/
│           ├── LeadsView.jsx  ← HITL review dashboard (main screen)
│           ├── PipelineView.jsx ← URL import + pipeline control
│           ├── CredentialsView.jsx ← Inbox management
│           └── StatsView.jsx  ← Analytics + funnel
├── prompts/
│   └── templates.py           ← Vision + Reasoning prompt templates
├── scripts/
│   └── run_pipeline.py        ← CLI runner
├── infra/
│   ├── Dockerfile.api
│   ├── Dockerfile.frontend
│   └── nginx.conf
├── docker-compose.yml
├── requirements.txt
├── alembic.ini
└── .env.example
```

---

## Selling This as a Product

This system is intentionally architected for resale:

- **Pluggable LLMs** — buyers pick their own provider/key. No lock-in.
- **Docker Compose** — one command deployment on any server.
- **SQLite default** — works out-of-box on a laptop, upgrades to Postgres for scale.
- **White-label ready** — change the logo/colors in `Sidebar.jsx`. The API is headless.
- **Extensible prompt system** — `prompts/templates.py` is cleanly separated for per-client customization.

**Packaging options:**

1. **SaaS** — host it, charge per lead or monthly subscription
2. **One-time license** — sell the Docker image + setup guide
3. **Done-for-you** — deploy it for clients as a managed service
4. **White-label agency tool** — reskin and bundle with your agency retainer

---

## Token Cost Estimates (per lead, approx.)

| Step                  | Model       | Input tokens | Output tokens | Cost        |
| --------------------- | ----------- | ------------ | ------------- | ----------- |
| Vision pass           | GPT-4o mini | ~800 (image) | ~150          | ~$0.001     |
| Reasoning pass        | GPT-4o mini | ~2,000       | ~500          | ~$0.003     |
| Follow-up (if needed) | GPT-4o mini | ~400         | ~100          | ~$0.0005    |
| **Total per lead**    |             |              |               | **~$0.004** |

At $0.004/lead, processing 1,000 leads costs ~$4. You close 1 client from that → ROI is infinite.

Switch to Groq (Llama 3.3 70B) and the cost drops to ~$0.0005/lead.


---

## Planned Improvements

### P0 — Security & Confirmed Runtime Fixes
- [x] Wire existing Fernet crypto module (`backend/utils/crypto.py`) in `backend/api/routes.py` and `backend/services/smtp_rotator.py` so SMTP/IMAP passwords are encrypted at rest, and add `CREDENTIAL_ENCRYPTION_KEY` to `.env.example` / `docker-compose.yml`
- [x] Add Bearer / `X-API-Key` API authentication middleware (`API_AUTH_TOKEN`) to protect all `/api/*` FastAPI endpoints
- [x] Mitigate SSRF in `backend/agents/scraper.py` & import routes (`backend/utils/url_guard.py`: restrict to `http`/`https`, block private/loopback/link-local IPs after DNS resolution, remove `--disable-web-security`)
- [x] Fix double-`?` query string bug in `frontend/src/api/client.js` using `URLSearchParams`
- [x] Fix analytics enum lookup (`s.value` instead of `str(s)`) in `backend/api/routes.py` so `reply_rate` reports accurately
- [x] Fix Docker & PostgreSQL startup: add `psycopg2-binary`, make sync engine lazy in `backend/db/session.py`, deduplicate `httpx` in `requirements.txt`, fix `infra/Dockerfile.frontend` build context/paths, and commit `frontend/package-lock.json`

### P1 — Architecture, Migrations & Tests
- [x] Initialize real `alembic/` migrations directory matching `alembic.ini` (`0001_initial_schema.py`)
- [x] Add standalone cron/scheduler runner (`scripts/run_followup.py`) plus API endpoints (`/api/pipeline/check-replies`, `/api/pipeline/followups`)
- [ ] *(Optional scale-up)* Replace FastAPI `BackgroundTasks` with ARQ/Celery + Redis for multi-worker deployments
- [x] Add `pytest` unit/integration tests (`tests/test_leadgen.py`) for auth, Fernet encryption, SSRF guard, routes, analytics, and suppression compliance

### P2 — Compliance & CI
- [x] Add suppression/opt-out table (`SuppressionEntry`), `/api/suppression` CRUD API, pre-send suppression checks, and automatic opt-out footer in `SMTPRotator`
- [x] Add GitHub Actions CI (`.github/workflows/ci.yml`: backend `pytest` + frontend `vite build`) and structured JSON logging (`backend/utils/logging_config.py`)
