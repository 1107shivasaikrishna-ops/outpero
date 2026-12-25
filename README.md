# AI Caller App — Outpero

AI-powered inbound voice receptionist and CRM pipeline built with Python, FastAPI, React, and PostgreSQL.

## What it does

1. Answers inbound phone calls, greets callers, and identifies itself as an AI assistant.
2. Identifies returning vs. new callers using normalized phone numbers (`+91...`).
3. Supports English, Telugu, and Hindi (code-mixing supported through Sarvam AI).
4. Collects customer name, requirement, email, and preferred appointment date/time.
5. Checks calendar availability and offers 2–3 available slots.
6. Reads back appointment details and books only after explicit confirmation.
7. Prevents double bookings and duplicate booking side effects through database constraints and idempotency.
8. Reports calendar or email failures honestly and records follow-up tasks.
9. Saves customer records, call transcripts, summaries, and lead stages in PostgreSQL.
10. Supports human handover when requested or when the conversation cannot proceed.

## Architecture

- `backend/` — FastAPI, SQLAlchemy 2 async, Alembic, Pipecat, and Plivo integrations.
- `dashboard/` — React, TypeScript, Vite, and Tailwind CSS.
- `phase0_voice_eval/` — Voice evaluation harness for Telugu, Hindi, and English.

## Technology Stack

**Backend**
- Python
- FastAPI
- SQLAlchemy
- PostgreSQL
- Alembic

**Frontend**
- React
- TypeScript
- Vite
- Tailwind CSS

**Integrations**
- Plivo — Telephony
- Sarvam AI — Speech and voice
- Google Calendar — Appointment calendar
- Resend — Email notifications

## Quick Start — Docker

Create your environment file:

```powershell
copy .env.example .env
```

Configure your local environment variables, including a strong `SECRET_KEY` and `ADMIN_PASSWORD`.

Start the application:

```powershell
docker compose up -d --build
```

### Local application URLs

- Dashboard: http://localhost:5173
- Backend API: http://localhost:8001
- API documentation: http://localhost:8001/docs
- Health check: http://localhost:8001/health
- Readiness check: http://localhost:8001/ready

## Phase-by-Phase Setup and Testing

### Phase 0 — Voice Evaluation

Configure `SARVAM_API_KEY` if using the live Sarvam service.

```powershell
cd phase0_voice_eval
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python run_eval.py
```

### Phase 1 — CRM Database and API

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt -r requirements-dev.txt
pytest tests/test_phase1_crm.py
```

### Phase 2 — Calendar and Confirmation Email

The application supports mock calendar and email providers for local demonstrations.

For live integrations, configure the required Google Calendar and Resend credentials.

```powershell
pytest tests/test_phase2_booking.py
```

### Phase 3 — AI Conversation Agent

The agent supports English, Telugu, and Hindi conversation flows.

```powershell
python -m app.scripts.chat_cli --lang en-IN
```

You can also test the agent through the dashboard's Agent Tester.

```powershell
pytest tests/test_phase3_agent.py
```

### Phase 4 — Telephone Integration

Live telephone calling requires:
- Plivo account and eligible telephone number.
- Plivo credentials and webhook configuration.
- Public HTTPS endpoint.
- Sarvam API credentials for live voice processing.

Local mock mode can be used without these external services.

### Phase 5 — Dashboard

```powershell
cd dashboard
npm install
npm run dev
```

The dashboard includes CRM pipeline, call history, appointment management, calendar, and AI Agent Testing Lab.

### Phase 6 — Testing and Deployment

Run backend tests:

```powershell
cd backend
python -m pytest -v
```

Build the frontend:

```powershell
cd dashboard
npm install
npm run build
```

## Demo Capabilities

The project supports a local demonstration using mock providers.

The demonstration workflow is:

**Customer → AI Agent → CRM → Availability Check → Appointment Booking → Email Confirmation → Dashboard**

Real telephone calls and external integrations require their respective accounts, credentials, and deployment configuration.

## Security

- Keep `.env` files and API keys private.
- Never commit passwords, tokens, or database files.
- Change default administrator credentials before deployment.
- Use HTTPS and secure production configuration for public deployment.
- Follow applicable privacy and telecommunications requirements.

## Project Status

Developed as an AI Caller and Python CRM Pipeline internship project.

**Project:** Outpero  
**Purpose:** AI-powered customer communication, CRM management, and appointment booking.