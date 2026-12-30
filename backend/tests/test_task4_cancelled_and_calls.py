from __future__ import annotations

import uuid

import plivo.utils.signature_v3 as plivo_sig_v3
import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.core import AgentEngine
from app.core.security import reconstruct_public_url  # noqa: F401
from app.db.models import Appointment, AppointmentStatus, Call, CallStatus
from app.services.calendar_service import get_mock_calendar
from app.services.email_service import get_mock_email
from tests.conftest import login_headers


@pytest.mark.asyncio
async def test_cancelled_booking_never_revived_on_replay_or_retry_sync_and_slot_rebookable(
    client: AsyncClient, db_session: AsyncSession
):
    h = await login_headers(client, "admin@test.com", "AdminPass!123")
    lead = (await client.post("/api/leads", headers=h, json={"phone": "9876503001", "name": "Cancel Replay"})).json()
    slot = (await client.get("/api/appointments/availability", headers=h, params={"limit": 1})).json()[0]

    # Book with explicit idempotency key
    b1 = await client.post(
        "/api/appointments",
        headers=h,
        json={
            "lead_id": lead["id"],
            "starts_at": slot["starts_at"],
            "attendee_email": "cr@example.com",
            "idempotency_key": "cancel-replay-key-1",
        },
    )
    assert b1.status_code == 201
    appt_id = b1.json()["id"]

    # Cancel it
    c1 = await client.post(f"/api/appointments/{appt_id}/cancel", headers=h)
    assert c1.status_code == 200
    assert c1.json()["status"] == "cancelled"

    # Replaying same idempotency_key must NEVER revive it
    replay = await client.post(
        "/api/appointments",
        headers=h,
        json={
            "lead_id": lead["id"],
            "starts_at": slot["starts_at"],
            "attendee_email": "cr@example.com",
            "idempotency_key": "cancel-replay-key-1",
        },
    )
    assert replay.json()["status"] == "cancelled"

    # retry-sync on cancelled appointment must NOT revive it
    retry = await client.post(f"/api/appointments/{appt_id}/retry-sync", headers=h)
    assert retry.status_code == 400
    appt_row = (await db_session.execute(select(Appointment).where(Appointment.id == uuid.UUID(appt_id)))).scalar_one()
    assert appt_row.status == AppointmentStatus.cancelled

    # A NEW booking attempt (no reused idempotency_key) for the same free slot MUST succeed
    b2 = await client.post(
        "/api/appointments",
        headers=h,
        json={
            "lead_id": lead["id"],
            "starts_at": slot["starts_at"],
            "attendee_email": "cr@example.com",
        },
    )
    assert b2.status_code == 201, b2.text
    assert b2.json()["id"] != appt_id
    assert b2.json()["status"] == "confirmed"


@pytest.mark.asyncio
async def test_same_conversation_can_rebook_after_cancellation(db_session: AsyncSession):
    engine = AgentEngine(calendar_provider=get_mock_calendar(), email_provider=get_mock_email())
    session, _, _ = await engine.start_session(db_session, phone="+919876503002", language="en-IN")

    await engine.handle_message(db_session, session.session_id, "My name is Kiran")
    await engine.handle_message(db_session, session.session_id, "I want a consultation, email kiran@test.com")
    await engine.handle_message(db_session, session.session_id, "1")
    r1 = await engine.handle_message(db_session, session.session_id, "Yes")
    assert r1.state == "booked"
    first_appt = r1.appointment
    assert first_appt is not None
    slot_start = first_appt.starts_at

    # Cancel that appointment out-of-band (DB + calendar)
    first_appt.status = AppointmentStatus.cancelled
    if first_appt.google_event_id:
        await get_mock_calendar().delete_event(event_id=first_appt.google_event_id)
    await db_session.commit()

    # In the same conversation, ask to book another appointment on the same free slot
    await engine.handle_message(db_session, session.session_id, "I want to book another appointment")
    await engine.handle_message(db_session, session.session_id, "Yes")
    await engine.handle_message(db_session, session.session_id, "Consultation")
    r_slot2 = await engine.handle_message(db_session, session.session_id, "1")
    assert r_slot2.state == "await_readback_yes"
    r2 = await engine.handle_message(db_session, session.session_id, "Yes")
    assert r2.state == "booked"
    assert r2.appointment is not None
    assert r2.appointment.id != first_appt.id
    assert r2.appointment.starts_at == slot_start


@pytest.mark.asyncio
async def test_outbound_call_reuses_call_row_across_start_session_and_plivo_hangup(
    client: AsyncClient, db_session: AsyncSession
):
    h = await login_headers(client, "admin@test.com", "AdminPass!123")
    lead = (await client.post("/api/leads", headers=h, json={"phone": "9876503003", "name": "Outbound Reuse"})).json()

    out = await client.post(
        "/api/calls/outbound",
        headers=h,
        json={"lead_id": lead["id"], "consent_confirmed": True, "reason": "Reminder"},
    )
    assert out.status_code == 201, out.text
    request_uuid = out.json()["provider_call_uuid"]
    call_id = out.json()["id"]

    # Simulate Plivo outbound-answer where CallUUID != RequestUUID
    plivo_call_uuid = "plivo-leg-uuid-999"
    engine = AgentEngine(calendar_provider=get_mock_calendar(), email_provider=get_mock_email())
    session, _, _ = await engine.start_session(
        db_session,
        phone="+919876503003",
        provider="plivo",
        provider_call_uuid=plivo_call_uuid,
        request_uuid=request_uuid,
        existing_call_id=uuid.UUID(call_id),
        direction="outbound",
    )
    assert str(session.call_id) == call_id

    calls = (await db_session.execute(select(Call).where(Call.lead_id == uuid.UUID(lead["id"])))).scalars().all()
    assert len(calls) == 1
    assert calls[0].provider_call_uuid == plivo_call_uuid

    # Simulate Plivo hangup callback using CallUUID
    hangup_url = "https://example.test/webhooks/plivo/hangup"
    form = {
        "CallUUID": plivo_call_uuid,
        "RequestUUID": request_uuid,
        "CallStatus": "completed",
        "Duration": "45",
        "From": "+919876503003",
        "To": "+918000000000",
    }
    nonce = "nonce-hangup-1"
    base_url = plivo_sig_v3.construct_post_url(hangup_url, form)
    sig = plivo_sig_v3.get_signature_v3(
        b"test_plivo_token_12345",
        base_url,
        nonce.encode("utf-8"),
    ).decode("utf-8")
    resp = await client.post(
        "/webhooks/plivo/hangup",
        data=form,
        headers={"X-Plivo-Signature-V3": sig, "X-Plivo-Signature-V3-Nonce": nonce},
    )
    assert resp.status_code == 200
    await db_session.refresh(calls[0])
    assert calls[0].status == CallStatus.completed
    assert calls[0].ended_at is not None
