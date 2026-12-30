# Outpero — Production Deployment Guide (Neon PostgreSQL + Render / Vercel)

## Why Streamlit Community Cloud Is Not Suitable
Outpero is a **FastAPI (REST + WebSocket) + React/Vite/TypeScript SPA + PostgreSQL (`asyncpg` + `btree_gist`)** application:
- Streamlit Community Cloud only runs a single `streamlit run` Python process on port `8501`, cannot build/serve a Vite React SPA, and does not expose FastAPI REST/WebSocket endpoints (`/api/*`, `/webhooks/plivo/*`).
- Therefore, the production architecture preserves the existing **FastAPI backend**, **React dashboard**, and **Neon PostgreSQL** database without rewriting or breaking working features.

---

## Recommended Production Platform
- **Database:** **Neon PostgreSQL** (already supports `btree_gist` exclusion constraints and SSL).
- **Backend API:** **Render Web Service (Docker)** using `render.yaml` / `backend/Dockerfile`.
- **Frontend Dashboard:** **Render Static Site** (`render.yaml`) or **Vercel** (`dashboard/vercel.json`).
- **Alternative (Self-Hosted VPS):** `docker compose --profile prod up -d --build` with `Caddyfile` (automatic Let's Encrypt HTTPS/WSS).

---

## Required Environment Variables

### Backend (`outpero-backend` on Render)
| Variable | Value / Notes |
|---|---|
| `ENVIRONMENT` | `production` |
| `DATABASE_URL` | Neon PostgreSQL connection string (`postgresql://...` or `postgresql+asyncpg://...` with `?sslmode=require` — auto-normalized for `asyncpg` + SSL) |
| `SECRET_KEY` | 32+ random characters (never use dev default) |
| `ADMIN_EMAIL` | Your admin login email |
| `ADMIN_PASSWORD` | Strong password (12+ chars) |
| `BUSINESS_NAME` | `Ekatha Apps` |
| `BUSINESS_TIMEZONE` | `Asia/Kolkata` |
| `CORS_ORIGINS` | Your deployed dashboard URL (e.g. `https://outpero-dashboard.onrender.com` or `https://your-app.vercel.app`) — no `*` |
| `PUBLIC_BASE_URL` | Your deployed backend URL (e.g. `https://outpero-backend.onrender.com`) |
| `VERIFY_PLIVO_WEBHOOKS` | `true` |
| `TELEPHONY_PROVIDER` | `plivo` for live calls, or `mock` (outbound calling disabled in production) |
| `PLIVO_AUTH_ID` / `PLIVO_AUTH_TOKEN` / `PLIVO_FROM_NUMBER` | Required when `TELEPHONY_PROVIDER=plivo` |
| `SARVAM_API_KEY` | Required for live voice STT/TTS (`saaras:v4`, `bulbul:v4-flash`) |
| `LLM_PROVIDER` / `LLM_MODEL` / `LLM_BASE_URL` / `LLM_API_KEY` | LLM configuration (`sarvam`, `groq`, or `openai_compat`) |
| `EMAIL_PROVIDER` | `mock` (free demo) or `resend` (requires `RESEND_API_KEY`, `EMAIL_FROM`) |
| `GOOGLE_CALENDAR_PROVIDER` | `mock` (free demo) or `google` (requires `GOOGLE_SERVICE_ACCOUNT_JSON` / `GOOGLE_CALENDAR_ID`) |

### Frontend (`outpero-dashboard` on Render or Vercel)
| Variable | Value |
|---|---|
| `VITE_API_URL` | Your deployed backend URL (e.g. `https://outpero-backend.onrender.com`) |

---

## Build, Migration & Startup Commands
- **Backend Docker CMD (runs automatically on container start):**
  ```sh
  alembic upgrade head && python -m app.scripts.seed && uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips='*'
  ```
- **Manual Neon Migration (from `backend/`):**
  ```sh
  alembic upgrade head
  python -m app.scripts.seed
  ```
- **Frontend Build (from `dashboard/`):**
  ```sh
  npm install && npm run build
  ```

---

## Post-Deployment Verification Checklist
1. `GET https://<backend-url>/health` → `{"status":"ok","app":"AI Caller App"}`
2. `GET https://<backend-url>/ready` → `{"status":"ready","database":"ok"}`
3. Open `https://<dashboard-url>` → Login with `ADMIN_EMAIL` / `ADMIN_PASSWORD`.
4. Open `/chat-test` → Start session, book a slot, verify appointment appears in `/calendar` and `/leads`.
5. Open `/book` → Verify public slots load and booking succeeds.
