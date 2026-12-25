# AGENTS.md — AI Caller App

Guidance for AI coding agents working in this repository.

## Overview
Inbound AI voice receptionist + CRM pipeline supporting **English (`en-IN`)**, **Telugu (`te-IN`)**, and **Hindi (`hi-IN`)**:
- **Backend:** FastAPI, SQLAlchemy 2 (async), Alembic, PostgreSQL (`btree_gist` exclusion constraint against double bookings; SQLite supported for local dev/tests).
- **Agent Brain:** Shared booking state machine in `backend/app/agent/core.py` (used identically by Phase 3 text/browser chat and Phase 4 live voice).
- **Voice & Telephony:** Pipecat (`pipecat-ai[sarvam]`) + Sarvam (`saaras:v4` STT, `bulbul:v4-flash` TTS) + Plivo India (`X-Plivo-Signature-V3` verified webhooks & 8 kHz WebSocket stream).
- **Calendar & Email:** Google Calendar API (`mock` or `google`) + Resend / Gmail API (`mock`, `resend`, or `gmail`) with idempotency keys and honest failure logging.
- **Dashboard:** React + TypeScript + Tailwind CSS in `dashboard/`.

## Key Commands

### Backend (`backend/`)
- Activate venv: `.\.venv\Scripts\Activate.ps1`
- Run tests: `.\.venv\Scripts\pytest.exe -v`
- Lint: `.\.venv\Scripts\ruff.exe check app tests`
- Run migrations & seed: `.\.venv\Scripts\alembic.exe upgrade head; .\.venv\Scripts\python.exe -m app.scripts.seed --demo`
- Start API server: `.\.venv\Scripts\uvicorn.exe app.main:app --host 0.0.0.0 --port 8000`
- Phase 3 CLI tester: `.\.venv\Scripts\python.exe -m app.scripts.chat_cli --lang te-IN`

### Dashboard (`dashboard/`)
- Install deps: `npm install`
- Dev server: `npm run dev` (`http://localhost:5173`)
- Type-check & build: `npm run build`

### Docker (`./`)
- Start full stack: `docker compose up -d --build`

## Non-Negotiable Rules
1. **No double bookings / no duplicate side effects:** Preserve `idempotency_key` checks in `backend/app/services/booking_service.py` and the PostgreSQL `ex_appointments_no_overlap` exclusion constraint.
2. **Readback before booking:** Never allow `confirm_booking` / `book_appointment_idempotent` from the agent without `readback_confirmed == True` after reading back date, time, and email.
3. **Never invent prices or availability:** Services with `price_inr = None` must never have a price fabricated; slots must come only from `find_available_slots()`.
4. **Honest failure & handover:** Calendar/email errors must be reported honestly and logged to `follow_ups`. Handover triggers on explicit human request or `stuck_count >= 2`.
5. **Security & India DPDP compliance:** Keep secrets in `.env`, verify Plivo V3 signatures on `/webhooks/plivo/*`, redact PII in logs (`backend/app/core/logging.py`), and keep dashboard routes behind JWT/cookie auth.
