from __future__ import annotations

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.core import AgentEngine
from app.services.calendar_service import get_mock_calendar
from app.services.email_service import get_mock_email


@pytest.mark.asyncio
async def test_public_booking_requires_explicit_consent(client: AsyncClient):
    slot = (await client.get("/api/public/availability", params={"limit": 1})).json()[0]

    # Omitting consent_confirmed must default to False and be rejected
    r_omitted = await client.post(
        "/api/public/book",
        json={
            "name": "No Consent",
            "phone": "+919876507001",
            "email": "noconsent@example.com",
            "starts_at": slot["starts_at"],
        },
    )
    assert r_omitted.status_code in (400, 422)

    # Explicit consent_confirmed=False must be rejected
    r_false = await client.post(
        "/api/public/book",
        json={
            "name": "No Consent",
            "phone": "+919876507001",
            "email": "noconsent@example.com",
            "starts_at": slot["starts_at"],
            "consent_confirmed": False,
        },
    )
    assert r_false.status_code in (400, 422)


@pytest.mark.asyncio
async def test_chat_start_session_does_not_record_consent_without_disclosure(
    db_session: AsyncSession,
):
    engine = AgentEngine(calendar_provider=get_mock_calendar(), email_provider=get_mock_email())
    _, _, lead_chat = await engine.start_session(
        db_session, phone="+919876507002", language="en-IN", provider="chat"
    )
    assert lead_chat.consent_recorded is False
    assert lead_chat.consent_at is None

    _, _, lead_voice = await engine.start_session(
        db_session,
        phone="+919876507003",
        language="en-IN",
        provider="plivo",
        provider_call_uuid="voice-consent-test-1",
    )
    assert lead_voice.consent_recorded is True
    assert lead_voice.consent_at is not None
