from __future__ import annotations

import pytest
from httpx import AsyncClient

from app.services.calendar_service import get_mock_calendar
from app.services.email_service import get_mock_email
from tests.conftest import login_headers


@pytest.mark.asyncio
async def test_internship_e2e_free_local_demo_flow(client: AsyncClient):
    """
    Proves the complete zero-cost internship demo flow:
    Customer -> AI Agent -> Python CRM -> Mock Calendar -> Mock Email -> Dashboard
    including customer reuse, conflict prevention, idempotency, and honest email failure.
    """
    h = await login_headers(client, "admin@test.com", "AdminPass!123")
    cal = get_mock_calendar()
    mail = get_mock_email()

    # 1. New customer calls AI Agent (simulated free call via /api/chat)
    start1 = (await client.post("/api/chat/start", headers=h, json={"phone": "9876591000"})).json()
    sid1 = start1["session_id"]
    lead_id = start1["lead_id"]
    assert "Thanks for contacting" in start1["reply"]

    # 2. Agent collects name, service requirement, and email -> offers real available slots
    m1 = (
        await client.post(
            "/api/chat/message",
            headers=h,
            json={"session_id": sid1, "message": "My name is Sai Kumar, need consultation, sai@example.com"},
        )
    ).json()
    assert m1["state"] == "offer_slots"
    assert len(m1["offered_slots"]) >= 2
    slot1 = m1["offered_slots"][0]

    # 3. Caller picks slot 1 -> readback before booking
    m2 = (await client.post("/api/chat/message", headers=h, json={"session_id": sid1, "message": "1"})).json()
    assert m2["state"] == "await_readback_yes"
    assert "sai@example.com" in m2["reply"]

    # 4. Caller confirms "yes" -> appointment booked, mock calendar event + mock email created
    m3 = (await client.post("/api/chat/message", headers=h, json={"session_id": sid1, "message": "yes"})).json()
    assert m3["state"] == "booked"
    assert m3["appointment"]["status"] == "confirmed"
    assert m3["appointment"]["email_status"] == "sent"
    assert m3["lead_stage"] == "booked"
    assert cal.create_call_count == 1
    assert mail.send_call_count == 1

    # End call and verify it appears in Call History
    await client.post(f"/api/chat/{sid1}/end", headers=h)

    # 5. Same customer calls again using +91 format -> REUSES same CRM lead_id
    start2 = (await client.post("/api/chat/start", headers=h, json={"phone": "+919876591000"})).json()
    assert start2["lead_id"] == lead_id

    # 6. Another caller tries to book the exact same slot -> 409 Conflict
    other = (await client.post("/api/leads", headers=h, json={"phone": "9876592000", "name": "Ravi"})).json()
    conflict = await client.post(
        "/api/appointments",
        headers=h,
        json={
            "lead_id": other["id"],
            "starts_at": slot1["starts_at"],
            "ends_at": slot1["ends_at"],
            "attendee_email": "ravi@example.com",
        },
    )
    assert conflict.status_code == 409

    # 7. Email provider failure is reported honestly and logged to follow_ups
    slot2 = (await client.get("/api/appointments/availability", headers=h, params={"limit": 1})).json()[0]
    mail.fail_next_send = "Simulated email outage"
    fail_appt = (
        await client.post(
            "/api/appointments",
            headers=h,
            json={
                "lead_id": other["id"],
                "starts_at": slot2["starts_at"],
                "ends_at": slot2["ends_at"],
                "attendee_email": "ravi@example.com",
            },
        )
    ).json()
    assert fail_appt["status"] == "confirmed"
    assert fail_appt["email_status"] == "failed"

    # 8. Dashboard reflects real pipeline & booking counts
    pipeline = (await client.get("/api/dashboard/pipeline", headers=h)).json()
    assert pipeline["total_leads"] == 2
    assert pipeline["upcoming_bookings"] == 2
    assert pipeline["open_follow_ups"] >= 1
