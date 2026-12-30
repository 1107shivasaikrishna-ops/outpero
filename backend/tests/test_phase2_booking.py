from __future__ import annotations

import pytest
from httpx import AsyncClient

from app.services.calendar_service import get_mock_calendar
from app.services.email_service import get_mock_email
from tests.conftest import login_headers


@pytest.mark.asyncio
async def test_booking_idempotency_and_no_double_booking(client: AsyncClient):
    h = await login_headers(client, "admin@test.com", "AdminPass!123")

    l1 = (await client.post("/api/leads", headers=h, json={"phone": "9876500011", "name": "Asha"})).json()
    l2 = (await client.post("/api/leads", headers=h, json={"phone": "9876500012", "name": "Ravi"})).json()

    slots = (await client.get("/api/appointments/availability", headers=h, params={"limit": 3})).json()
    assert len(slots) == 3
    chosen = slots[0]

    # First booking succeeds
    payload = {
        "lead_id": l1["id"],
        "starts_at": chosen["starts_at"],
        "ends_at": chosen["ends_at"],
        "attendee_email": "asha@example.com",
        "idempotency_key": "idem-booking-001",
        "confirmed_by_caller": True,
    }
    b1 = await client.post("/api/appointments", headers=h, json=payload)
    assert b1.status_code == 201, b1.text
    assert b1.json()["status"] == "confirmed"
    assert b1.json()["email_status"] == "sent"

    # Exact retry with same idempotency_key produces ZERO duplicates
    b1_retry = await client.post("/api/appointments", headers=h, json=payload)
    assert b1_retry.status_code == 201
    assert b1_retry.json()["id"] == b1.json()["id"]
    assert get_mock_calendar().create_call_count == 1
    assert get_mock_email().send_call_count == 1

    # Different caller trying the SAME slot gets 409 Conflict (no double booking!)
    b2 = await client.post(
        "/api/appointments",
        headers=h,
        json={
            "lead_id": l2["id"],
            "starts_at": chosen["starts_at"],
            "ends_at": chosen["ends_at"],
            "attendee_email": "ravi@example.com",
            "idempotency_key": "idem-booking-002",
        },
    )
    assert b2.status_code == 409

    # Lead stage automatically moved to booked
    lead_after = (await client.get(f"/api/leads/{l1['id']}", headers=h)).json()
    assert lead_after["stage"] == "booked"


@pytest.mark.asyncio
async def test_honest_failure_and_safe_retry_sync(client: AsyncClient):
    h = await login_headers(client, "admin@test.com", "AdminPass!123")
    lead = (await client.post("/api/leads", headers=h, json={"phone": "9876500022", "name": "Kiran"})).json()
    slot = (await client.get("/api/appointments/availability", headers=h, params={"limit": 1})).json()[0]

    # Simulate email provider outage; calendar succeeds
    get_mock_email().fail_next_send = "SMTP 503 temporary outage"
    b = await client.post(
        "/api/appointments",
        headers=h,
        json={
            "lead_id": lead["id"],
            "starts_at": slot["starts_at"],
            "ends_at": slot["ends_at"],
            "attendee_email": "kiran@example.com",
            "idempotency_key": "idem-fail-email",
        },
    )
    assert b.status_code == 201
    appt = b.json()
    assert appt["status"] == "confirmed"
    assert appt["email_status"] == "failed"
    assert "503" in appt["email_error"]

    # Follow-up task logged for staff
    fups = (await client.get("/api/follow-ups", headers=h, params={"open_only": True})).json()
    assert any(f["reason"] == "email_failed" for f in fups)

    # Safe retry sends email WITHOUT creating a duplicate calendar event
    retried = await client.post(f"/api/appointments/{appt['id']}/retry-sync", headers=h)
    assert retried.status_code == 200
    assert retried.json()["email_status"] == "sent"
    assert get_mock_calendar().create_call_count == 1
    assert get_mock_email().send_call_count == 1

    # Simulate calendar outage on second slot
    slot2 = (await client.get("/api/appointments/availability", headers=h, params={"limit": 1})).json()[0]
    get_mock_calendar().fail_next_create = "Google Calendar 500"
    b2 = await client.post(
        "/api/appointments",
        headers=h,
        json={
            "lead_id": lead["id"],
            "starts_at": slot2["starts_at"],
            "ends_at": slot2["ends_at"],
            "attendee_email": "kiran@example.com",
            "idempotency_key": "idem-fail-cal",
        },
    )
    assert b2.status_code == 201
    assert b2.json()["status"] == "calendar_failed"
    assert b2.json()["email_status"] == "sent"


@pytest.mark.asyncio
async def test_resend_provider_missing_creds_failure_and_success(monkeypatch):
    from unittest.mock import AsyncMock, MagicMock

    from app.core.config import Settings
    from app.services.email_service import EmailSendError, ResendEmailProvider

    # 1. Missing RESEND_API_KEY
    p_missing = ResendEmailProvider(Settings(email_provider="resend", resend_api_key="", email_from="noreply@outpero.in"))
    with pytest.raises(EmailSendError, match="RESEND_API_KEY"):
        await p_missing.send(
            to_email="user@example.com",
            subject="Confirmed",
            text_body="Hi",
            html_body="<p>Hi</p>",
            idempotency_key="appt-confirm-1",
        )

    # 2. Placeholder EMAIL_FROM
    p_placeholder = ResendEmailProvider(
        Settings(email_provider="resend", resend_api_key="re_test_key", email_from="bookings@yourdomain.com")
    )
    with pytest.raises(EmailSendError, match="EMAIL_FROM"):
        await p_placeholder.send(
            to_email="user@example.com",
            subject="Confirmed",
            text_body="Hi",
            html_body="<p>Hi</p>",
            idempotency_key="appt-confirm-2",
        )

    # 3. Successful Resend response (mocked HTTP, sends Idempotency-Key)
    ok_resp = MagicMock(status_code=200)
    ok_resp.json.return_value = {"id": "re_msg_123"}
    mock_post = AsyncMock(return_value=ok_resp)
    mock_client = AsyncMock()
    mock_client.__aenter__.return_value.post = mock_post
    monkeypatch.setattr("app.services.email_service.httpx.AsyncClient", lambda timeout: mock_client)

    p_ok = ResendEmailProvider(
        Settings(email_provider="resend", resend_api_key="re_test_key", email_from="noreply@outpero.in")
    )
    res = await p_ok.send(
        to_email="user@example.com",
        subject="Confirmed",
        text_body="Hi",
        html_body="<p>Hi</p>",
        idempotency_key="appt-confirm-3",
    )
    assert res.provider == "resend"
    assert res.provider_message_id == "re_msg_123"
    assert mock_post.call_args.kwargs["headers"]["Idempotency-Key"] == "appt-confirm-3"

    # 4. Provider 500 error raises EmailSendError without leaking secrets
    err_resp = MagicMock(status_code=500)
    mock_post.return_value = err_resp
    with pytest.raises(EmailSendError, match="500"):
        await p_ok.send(
            to_email="user@example.com",
            subject="Confirmed",
            text_body="Hi",
            html_body="<p>Hi</p>",
            idempotency_key="appt-confirm-4",
        )

    # 5. Never send to EMAIL_FROM or empty recipient
    with pytest.raises(EmailSendError, match="EMAIL_FROM"):
        await p_ok.send(
            to_email="noreply@outpero.in",
            subject="Confirmed",
            text_body="Hi",
            html_body="<p>Hi</p>",
            idempotency_key="appt-confirm-5",
        )


@pytest.mark.asyncio
async def test_two_customers_receive_emails_at_their_own_addresses(client: AsyncClient):
    h = await login_headers(client, "admin@test.com", "AdminPass!123")
    mail = get_mock_email()

    # Customer 1 via agent conversation
    s1 = (await client.post("/api/chat/start", headers=h, json={"phone": "9876501111"})).json()["session_id"]
    await client.post(
        "/api/chat/message",
        headers=h,
        json={"session_id": s1, "message": "My name is Ananya, need consultation, ananya.one@example.com"},
    )
    await client.post("/api/chat/message", headers=h, json={"session_id": s1, "message": "1"})
    r1 = (await client.post("/api/chat/message", headers=h, json={"session_id": s1, "message": "yes"})).json()
    assert r1["appointment"]["attendee_email"] == "ananya.one@example.com"
    assert r1["appointment"]["email_status"] == "sent"

    # Customer 2 via agent conversation
    s2 = (await client.post("/api/chat/start", headers=h, json={"phone": "9876502222"})).json()["session_id"]
    await client.post(
        "/api/chat/message",
        headers=h,
        json={"session_id": s2, "message": "My name is Rohan, need consultation, rohan.two@example.com"},
    )
    await client.post("/api/chat/message", headers=h, json={"session_id": s2, "message": "1"})
    r2 = (await client.post("/api/chat/message", headers=h, json={"session_id": s2, "message": "yes"})).json()
    assert r2["appointment"]["attendee_email"] == "rohan.two@example.com"
    assert r2["appointment"]["email_status"] == "sent"

    recipients = {entry["to"] for entry in mail.sent.values()}
    assert recipients == {"ananya.one@example.com", "rohan.two@example.com"}


@pytest.mark.asyncio
async def test_public_booking_and_admin_calendar_reschedule(client: AsyncClient):
    # 1. Public endpoints require no login and only return open slots (no PII)
    services = (await client.get("/api/public/services")).json()
    assert len(services) >= 1
    slots = (await client.get("/api/public/availability", params={"limit": 3})).json()
    assert len(slots) == 3
    assert "email" not in str(slots).lower()
    assert "phone" not in str(slots).lower()

    # 2. Customer books from website
    chosen, next_slot = slots[0], slots[1]
    booked = await client.post(
        "/api/public/book",
        json={
            "name": "Meera Nair",
            "phone": "9876503333",
            "email": "meera@example.com",
            "service_id": services[0]["id"],
            "starts_at": chosen["starts_at"],
            "ends_at": chosen["ends_at"],
            "preferred_language": "en-IN",
            "consent_confirmed": True,
        },
    )
    assert booked.status_code == 201, booked.text
    appt_id = booked.json()["appointment_id"]

    # 3. Same slot is now unavailable to a second customer
    dup = await client.post(
        "/api/public/book",
        json={
            "name": "Other User",
            "phone": "9876504444",
            "email": "other@example.com",
            "service_id": services[0]["id"],
            "starts_at": chosen["starts_at"],
            "ends_at": chosen["ends_at"],
            "consent_confirmed": True,
        },
    )
    assert dup.status_code == 409

    # 4. Visible in admin calendar with lead name/phone/service enriched
    h = await login_headers(client, "admin@test.com", "AdminPass!123")
    cal_status = (await client.get("/api/appointments/calendar-status", headers=h)).json()
    assert cal_status["timezone"] == "Asia/Kolkata"

    admin_list = (await client.get("/api/appointments", headers=h, params={"q": "Meera"})).json()
    assert len(admin_list) == 1
    assert admin_list[0]["id"] == appt_id
    assert admin_list[0]["lead_name"] == "Meera Nair"
    assert admin_list[0]["service_name"] == "General Consultation"

    # 5. Admin reschedules appointment to next_slot
    resched = await client.post(
        f"/api/appointments/{appt_id}/reschedule",
        headers=h,
        json={"starts_at": next_slot["starts_at"], "ends_at": next_slot["ends_at"]},
    )
    assert resched.status_code == 200, resched.text
    assert resched.json()["starts_at"][:16] == next_slot["starts_at"][:16]
