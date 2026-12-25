# AI Caller App

Production-ready inbound AI voice receptionist + CRM pipeline built in **6 tested phases**.

## What it does
1. Answers inbound phone calls, greets callers, and clearly states it is an AI assistant (with DPDP notice).
2. Identifies returning vs. new callers by phone number (`+91...`).
3. Speaks **English, Telugu, and Hindi** (code-mixing supported via Sarvam AI `saaras:v4` + `bulbul:v4-flash`).
4. Collects name, requirement, email, and preferred day/time.
5. Checks **real calendar availability** and offers 2–3 open slots.
6. Reads back date, time, and email — and **books only after an explicit "yes"**.
7. Prevents double bookings (PostgreSQL `btree_gist` exclusion constraint) and duplicate events/emails (idempotency keys + deterministic Google event IDs).
8. Reports calendar or email failures honestly to the caller and logs a `follow_ups` task for staff.
9. Saves transcript, summary, estimated cost, and lead stage in PostgreSQL (`New → Contacted → Qualified → Booked → Completed → Won/Lost`).
10. Transfers to a human if requested or after **2 stuck turns**.

## Architecture
See `backend/` (FastAPI + SQLAlchemy 2 async + Alembic + Pipecat + Plivo V3 webhooks), `dashboard/` (React + TypeScript + Tailwind), and `phase0_voice_eval/` (8 kHz Telugu/Hindi/English Sarvam test harness).

## Quick Start (All Phases with Docker)
```powershell
copy .env.example .env
# Edit .env: set SECRET_KEY (32+ random chars) and ADMIN_PASSWORD
docker compose up --build
```
- Backend API & docs: `http://localhost:8000/docs` (disabled when `ENVIRONMENT=production`)
- Health / readiness: `http://localhost:8000/health` and `http://localhost:8000/ready`
- Dashboard: `http://localhost:5173` (sign in with `ADMIN_EMAIL` / `ADMIN_PASSWORD`)

## Phase-by-Phase Setup & Test Checklists

### Phase 0 — Telugu / Hindi / English 8 kHz Voice Test
- Set `SARVAM_API_KEY` in `.env` (₹100 free signup credits at Sarvam).
- Run `cd phase0_voice_eval; python -m venv .venv; .\.venv\Scripts\Activate.ps1; pip install -r requirements.txt; python run_eval.py`.
- Note: Sarvam's official docs confirm `bulbul:v4-flash` supports Telugu (`te-IN`) with cross-compatible personas at ₹2.00/1,000 chars (cheaper & faster than `bulbul:v3`). You can test switching `te-IN` in `phase0_voice_eval/scripts.json` to `bulbul:v4-flash` with `aparna_en_edtech`.
- **Checklist:** `run_eval.py` exits `0`; `te_email` and `hi_time_email` capture email; `ttfp_ms < 1500`.

### Phase 1 — CRM Database & API
```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt -r requirements-dev.txt
pytest tests/test_phase1_crm.py
# With PostgreSQL running:
alembic upgrade head
python -m app.scripts.seed --demo
uvicorn app.main:app --reload
```
- **Checklist:** Unauthenticated calls return `401`; staff cannot access admin routes (`403`); phone numbers normalize to `+91...`; stage transitions write `stage_history`; DPDP erase anonymizes caller PII.

### Phase 2 — Google Calendar & Confirmation Email
- Default `.env` uses `GOOGLE_CALENDAR_PROVIDER=mock` and `EMAIL_PROVIDER=mock`.
- For real Google Calendar: set `GOOGLE_CALENDAR_PROVIDER=google`, `GOOGLE_CALENDAR_ID`, and either Service Account JSON/file or OAuth2 refresh token.
- For real emails (recommended): sign up at Resend, verify your domain, set `EMAIL_PROVIDER=resend`, `RESEND_API_KEY`, and `EMAIL_FROM`.
- Test: `pytest tests/test_phase2_booking.py`.
- **Checklist:** Overlapping slot returns `409`; repeat request with same `idempotency_key` creates 1 DB row, 1 calendar event, 1 email; simulated outage creates `follow_ups` task; `POST /api/appointments/{id}/retry-sync` completes only the failed side effect.

### Phase 3 — Text Chat Version of the Agent
- Run inside backend venv: `python -m app.scripts.chat_cli --lang te-IN` (or `en-IN` / `hi-IN`), or use the **Agent Tester** page in the dashboard.
- Optional real LLM: set `LLM_PROVIDER=sarvam` + `SARVAM_API_KEY`, **or** `LLM_PROVIDER=groq` + `GROQ_API_KEY`. Without a key, the deterministic EN/TE/HI booking engine runs automatically.
- Test: `pytest tests/test_phase3_agent.py`.
- **Checklist:** Agent introduces itself as AI; never quotes unverified prices; refuses to book before readback + "yes"; hands over on human request or 2 stuck turns.

### Phase 4 — Real Phone Calls (Plivo India + Pipecat)
1. Complete Plivo India KYC (Certificate of Incorporation, GST/PAN) and rent a `+91` voice number (₹200/month; inbound ₹0.38/min).
2. Install voice deps (or build Docker with `--build-arg INSTALL_VOICE=true`): `pip install -r backend/requirements-voice.txt`.
3. Expose backend over HTTPS (`ngrok http 8000` for testing, or domain + Caddy/Nginx TLS in prod).
4. Set `PUBLIC_BASE_URL`, `PLIVO_AUTH_ID`, `PLIVO_AUTH_TOKEN`, `PLIVO_FROM_NUMBER`, `SARVAM_API_KEY`, `HUMAN_HANDOVER_PHONE` in `.env`.
5. In Plivo Console, point the number's **Answer URL** to `POST https://<your-domain>/webhooks/plivo/answer` and **Hangup URL** to `POST https://<your-domain>/webhooks/plivo/hangup`.
6. Test webhooks: `pytest tests/test_phase4_webhooks.py`.
- **Checklist:** Unsigned webhook returns `403`; live call in EN/TE/HI responds in <1.5 s; interrupting mid-sentence stops TTS; saying "agent" transfers via `<Dial>`; missed call appears in Calls → Missed / Failed.

### Phase 5 — Dashboard
```powershell
cd dashboard
npm install
npm run dev
```
- **Checklist:** Login gate works; Pipeline board shows all 7 stages and moves leads; Lead Detail shows history, appointments, follow-ups, and admin DPDP erase; Calls shows transcripts & missed/failed filter; Bookings supports Retry Sync & Cancel.

### Phase 6 — Tests, Logging, Retention & Production
- Run all tests: `cd backend && pytest`
- Build dashboard: `cd dashboard && npm run build`
- Daily DPDP retention job (cron / Task Scheduler): `python -m app.scripts.retention_cleanup`
- Production Docker: set `ENVIRONMENT=production`, strong `SECRET_KEY`, `VERIFY_PLIVO_WEBHOOKS=true`, `RECORD_CALL_AUDIO=false`, HTTPS reverse proxy (e.g., Caddy).

## Estimated Cost per Call Minute (INR, Dec 2026)
- Plivo India inbound: ₹0.38/min (+ ₹200/mo number)
- Sarvam `saaras:v4` STT: ₹0.49/min
- Sarvam `bulbul:v4-flash` TTS: ₹0.80–₹1.20/min (₹2.00 / 1,000 chars)
- LLM (`sarvam-105b-conversations` or Groq `gpt-oss-120b`): ₹0.05–₹0.19/min
- Google Calendar API & Resend free tier (≤3,000/mo): ₹0.00
- **Total:** **~₹1.72 – ₹2.26 / min** (~₹6 per 3-minute booking call)
