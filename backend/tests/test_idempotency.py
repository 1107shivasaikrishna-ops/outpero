from __future__ import annotations

import pytest
from httpx import AsyncClient

from app.services.calendar_service import get_mock_calendar
from app.services.email_service import get_mock_email
from tests.conftest import login_headers


@pytest.mark.asyncio
async def test_double_click_and_repeated_public_booking_idempotent(client: AsyncClient):
    """Same customer + same slot submitted repeatedly returns the original appointment."""
    services = (await client.get("/api/public/services")).json()
    slot = (await client.get("/api/public/availability", params={"limit": 1})).json()[0]
    payload = {
        "name": "Devika Rao",
        "phone": "9876590001",
        "email": "devika@example.com",
        "service_id": services[0]["id"],
        "starts_at": slot["starts_at"],
        "ends_at": slot["ends_at"],
        "preferred_language": "en-IN",
        "consent_confirmed": True,
    }

    r1 = await client.post("/api/public/book", json=payload)
    assert r1.status_code == 201, r1.text

    # Second identical click/retry gets 409 (slot taken) or returns same booking — never creates a duplicate!
    r2 = await client.post("/api/public/book", json=payload)
    assert r2.status_code in (200, 201, 409)

    h = await login_headers(client, "admin@test.com", "AdminPass!123")
    all_appts = (await client.get("/api/appointments", headers=h, params={"q": "Devika"})).json()
    assert len(all_appts) == 1
    assert get_mock_calendar().create_call_count == 1
    assert get_mock_email().send_call_count == 1


@pytest.mark.asyncio
async def test_repeated_api_request_with_idempotency_key_returns_original(client: AsyncClient):
    h = await login_headers(client, "admin@test.com", "AdminPass!123")
    lead = (await client.post("/api/leads", headers=h, json={"phone": "9876590002", "name": "Arjun"})).json()
    slot = (await client.get("/api/appointments/availability", headers=h, params={"limit": 1})).json()[0]

    body = {
        "lead_id": lead["id"],
        "starts_at": slot["starts_at"],
        "ends_at": slot["ends_at"],
        "attendee_email": "arjun@example.com",
        "idempotency_key": "retry-key-arjun-001",
        "confirmed_by_caller": True,
    }
    first = await client.post("/api/appointments", headers=h, json=body)
    second = await client.post("/api/appointments", headers=h, json=body)
    assert first.status_code == 201
    assert second.status_code == 201
    assert first.json()["id"] == second.json()["id"]
    assert get_mock_calendar().create_call_count == 1
    assert get_mock_email().send_call_count == 1


@pytest.mark.asyncio
async def test_two_intentional_bookings_same_customer_different_slots(client: AsyncClient):
    h = await login_headers(client, "admin@test.com", "AdminPass!123")
    lead = (await client.post("/api/leads", headers=h, json={"phone": "9876590003", "name": "Neha"})).json()
    slots = (await client.get("/api/appointments/availability", headers=h, params={"limit": 2})).json()
    assert len(slots) == 2

    b1 = await client.post(
        "/api/appointments",
        headers=h,
        json={
            "lead_id": lead["id"],
            "starts_at": slots[0]["starts_at"],
            "ends_at": slots[0]["ends_at"],
            "attendee_email": "neha@example.com",
        },
    )
    b2 = await client.post(
        "/api/appointments",
        headers=h,
        json={
            "lead_id": lead["id"],
            "starts_at": slots[1]["starts_at"],
            "ends_at": slots[1]["ends_at"],
            "attendee_email": "neha@example.com",
        },
    )
    assert b1.status_code == 201
    assert b2.status_code == 201
    assert b1.json()["id"] != b2.json()["id"]
    assert get_mock_calendar().create_call_count == 2
    assert get_mock_email().send_call_count == 2


@pytest.mark.asyncio
async def test_reschedule_updates_existing_appointment_id(client: AsyncClient):
    h = await login_headers(client, "admin@test.com", "AdminPass!123")
    lead = (await client.post("/api/leads", headers=h, json={"phone": "9876590004", "name": "Karthik"})).json()
    slots = (await client.get("/api/appointments/availability", headers=h, params={"limit": 2})).json()

    created = (
        await client.post(
            "/api/appointments",
            headers=h,
            json={
                "lead_id": lead["id"],
                "starts_at": slots[0]["starts_at"],
                "ends_at": slots[0]["ends_at"],
                "attendee_email": "karthik@example.com",
            },
        )
    ).json()

    resched = await client.post(
        f"/api/appointments/{created['id']}/reschedule",
        headers=h,
        json={"starts_at": slots[1]["starts_at"], "ends_at": slots[1]["ends_at"]},
    )
    assert resched.status_code == 200
    assert resched.json()["id"] == created["id"]
    assert resched.json()["starts_at"][:16] == slots[1]["starts_at"][:16]

    all_appts = (await client.get("/api/appointments", headers=h, params={"q": "Karthik"})).json()
    assert len(all_appts) == 1
    assert get_mock_email().send_call_count == 1
