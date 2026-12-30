from __future__ import annotations

import pytest
from httpx import AsyncClient

from tests.conftest import login_headers


@pytest.mark.asyncio
async def test_existing_customer_reused_across_calls_and_phone_formats(client: AsyncClient):
    h = await login_headers(client, "admin@test.com", "AdminPass!123")

    # First inbound call with 10-digit Indian format
    c1 = (await client.post("/api/chat/start", headers=h, json={"phone": "9876580001"})).json()
    lead_id = c1["lead_id"]

    # Second call with leading 0
    c2 = (await client.post("/api/chat/start", headers=h, json={"phone": "09876580001"})).json()
    assert c2["lead_id"] == lead_id

    # Third call with full E.164
    c3 = (await client.post("/api/chat/start", headers=h, json={"phone": "+919876580001"})).json()
    assert c3["lead_id"] == lead_id

    # Exactly ONE lead record exists
    leads = (await client.get("/api/leads", headers=h, params={"q": "9876580001"})).json()
    assert len(leads) == 1


@pytest.mark.asyncio
async def test_existing_customer_books_again_and_updates_details_without_duplicate_lead(client: AsyncClient):
    h = await login_headers(client, "admin@test.com", "AdminPass!123")
    services = (await client.get("/api/public/services")).json()
    slots = (await client.get("/api/public/availability", params={"limit": 2})).json()

    # Booking 1 via public website
    b1 = (
        await client.post(
            "/api/public/book",
            json={
                "name": "Sita Devi",
                "phone": "9876580002",
                "email": "sita.old@example.com",
                "service_id": services[0]["id"],
                "starts_at": slots[0]["starts_at"],
                "ends_at": slots[0]["ends_at"],
                "consent_confirmed": True,
            },
        )
    ).json()

    # Booking 2 via public website with corrected email & same normalized phone
    b2 = (
        await client.post(
            "/api/public/book",
            json={
                "name": "Sita Devi",
                "phone": "+919876580002",
                "email": "sita.new@example.com",
                "service_id": services[0]["id"],
                "starts_at": slots[1]["starts_at"],
                "ends_at": slots[1]["ends_at"],
                "consent_confirmed": True,
            },
        )
    ).json()

    assert b1["appointment_id"] != b2["appointment_id"]

    # Still only ONE customer/lead record, preserving original lead email (Task 2) and BOTH appointments attached
    leads = (await client.get("/api/leads", headers=h, params={"q": "9876580002"})).json()
    assert len(leads) == 1
    assert leads[0]["email"] == "sita.old@example.com"

    detail = (await client.get(f"/api/leads/{leads[0]['id']}", headers=h)).json()
    assert len(detail["appointments"]) == 2
