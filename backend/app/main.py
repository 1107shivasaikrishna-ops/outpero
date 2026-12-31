from __future__ import annotations

import logging
import uuid

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.api import (
    agent_lab,
    appointments,
    auth,
    calls,
    chat,
    dashboard,
    follow_ups,
    leads,
    public_booking,
    services,
    webhooks_plivo,
    webhooks_superfone,
)
from app.core.config import get_settings
from app.core.logging import configure_logging
from app.db.session import AsyncSessionLocal

settings = get_settings()
configure_logging(settings.log_level)
logger = logging.getLogger(__name__)

if settings.environment == "production":
    if settings.telephony_provider != "plivo" or not (settings.plivo_auth_id and settings.plivo_auth_token):
        logger.warning(
            "Startup notice: Telephony is not configured for live calls "
            "(TELEPHONY_PROVIDER=%s); outbound calling is disabled.",
            settings.telephony_provider,
        )
    if not settings.sarvam_api_key:
        logger.warning("Startup notice: SARVAM_API_KEY is not set; live voice STT/TTS is disabled.")
    if not (settings.llm_api_key or settings.groq_api_key):
        logger.warning("Startup notice: No LLM API key set; agent will use deterministic fallback.")
    if settings.google_calendar_provider != "google":
        logger.warning("Startup notice: GOOGLE_CALENDAR_PROVIDER=%s; using mock calendar.", settings.google_calendar_provider)
    if settings.email_provider == "mock":
        logger.warning("Startup notice: EMAIL_PROVIDER=mock; confirmation emails will not be delivered externally.")

app = FastAPI(
    title=settings.app_name,
    version="1.0.0",
    docs_url="/docs" if settings.environment != "production" else None,
    redoc_url=None,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)


@app.middleware("http")
async def add_security_and_request_id(request: Request, call_next):
    req_id = request.headers.get("X-Request-ID", uuid.uuid4().hex[:16])
    response = await call_next(request)
    response.headers["X-Request-ID"] = req_id
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    return response


@app.get("/health", tags=["health"])
async def health() -> dict[str, str]:
    return {"status": "ok", "app": settings.app_name}


@app.get("/ready", tags=["health"])
async def ready():
    try:
        async with AsyncSessionLocal() as db:
            await db.execute(text("SELECT 1"))
        return {"status": "ready", "database": "ok"}
    except Exception:
        logger.exception("Readiness check failed")
        return JSONResponse(
            status_code=503,
            content={"status": "not_ready", "database": "unavailable"},
        )


app.include_router(auth.router)
app.include_router(services.router)
app.include_router(leads.router)
app.include_router(calls.router)
app.include_router(appointments.router)
app.include_router(follow_ups.router)
app.include_router(dashboard.router)
app.include_router(chat.router)
app.include_router(agent_lab.router)
app.include_router(public_booking.router)
app.include_router(webhooks_plivo.router)
app.include_router(webhooks_superfone.router)
