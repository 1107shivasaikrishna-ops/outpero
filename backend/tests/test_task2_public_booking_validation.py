from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import FollowUp, Lead, LeadStage, Service
from app.services.business_config import get_business_tz
from tests.conftest import login_headers


@pytest.mark.asyncio
async def test_public_booking_rejects_naive_and_invalid_slot_times(client: AsyncClient):
    services = (await client.get("/api/public/services")).json()
    svc_id = services[0]["id"]
    tz = get_business_tz()

    # 1. Naive datetime rejected (422)
    naive = datetime.now(tz).replace(tzinfo=None, hour=10, minute=0, second=0, microsecond=0) + timedelta(days=1)
    r_naive = await client.post(
        "/api/public/book",
        json={
            "name": "Test User",
            "phone": "+919876501001",
            "email": "t1@example.com",
            "service_id": svc_id,
            "starts_at": naive.isoformat(),
            "consent_confirmed": True,
        },
    )
    assert r_naive.status_code == 422

    # 2. Past time rejected
    past = datetime.now(UTC) - timedelta(hours=2)
    r_past = await client.post(
        "/api/public/book",
        json={
            "name": "Test User",
            "phone": "+919876501001",
            "email": "t1@example.com",
            "service_id": svc_id,
            "starts_at": past.isoformat(),
            "consent_confirmed": True,
        },
    )
    assert r_past.status_code == 400

    # 3. Lunch break / outside hours / off-grid rejected
    tomorrow = (datetime.now(tz) + timedelta(days=1)).date()
    # Find next weekday (Mon-Fri) so business hours apply
    while tomorrow.weekday() >= 5:
        tomorrow += timedelta(days=1)

    lunch_dt = datetime(tomorrow.year, tomorrow.month, tomorrow.day, 13, 0, tzinfo=tz)
    off_grid_dt = datetime(tomorrow.year, tomorrow.month, tomorrow.day, 10, 7, tzinfo=tz)
    late_dt = datetime(tomorrow.year, tomorrow.month, tomorrow.day, 22, 0, tzinfo=tz)
    too_far_dt = datetime.now(tz).replace(hour=10, minute=0, second=0, microsecond=0) + timedelta(days=30)

    for bad_dt in (lunch_dt, off_grid_dt, late_dt, too_far_dt):
        r = await client.post(
            "/api/public/book",
            json={
                "name": "Test User",
                "phone": "+919876501001",
                "email": "t1@example.com",
                "service_id": svc_id,
                "starts_at": bad_dt.isoformat(),
                "consent_confirmed": True,
            },
        )
        assert r.status_code == 400, f"Expected 400 for {bad_dt}, got {r.status_code}: {r.text}"


@pytest.mark.asyncio
async def test_public_booking_rejects_unknown_or_inactive_service_and_ignores_client_ends_at(
    client: AsyncClient, db_session: AsyncSession
):
    inactive_svc = Service(
        code="inactive_svc",
        name="Inactive Service",
        duration_minutes=45,
        is_active=False,
    )
    db_session.add(inactive_svc)
    await db_session.commit()

    slot = (await client.get("/api/public/availability", params={"limit": 1})).json()[0]

    # Inactive service on availability & book
    r_avail = await client.get("/api/public/availability", params={"service_id": str(inactive_svc.id)})
    assert r_avail.status_code in (400, 404)

    r_inact = await client.post(
        "/api/public/book",
        json={
            "name": "Test User",
            "phone": "+919876501002",
            "email": "t2@example.com",
            "service_id": str(inactive_svc.id),
            "starts_at": slot["starts_at"],
            "consent_confirmed": True,
        },
    )
    assert r_inact.status_code in (400, 404)

    # Unknown service
    r_unk = await client.post(
        "/api/public/book",
        json={
            "name": "Test User",
            "phone": "+919876501002",
            "email": "t2@example.com",
            "service_id": "00000000-0000-0000-0000-000000000999",
            "starts_at": slot["starts_at"],
            "consent_confirmed": True,
        },
    )
    assert r_unk.status_code in (400, 404)

    # Client-sent ends_at (5 hours later) must be ignored
    services = (await client.get("/api/public/services")).json()
    svc = services[0]
    start_dt = datetime.fromisoformat(slot["starts_at"])
    fake_end = start_dt + timedelta(hours=5)
    r_ok = await client.post(
        "/api/public/book",
        json={
            "name": "Test User",
            "phone": "+919876501002",
            "email": "t2@example.com",
            "service_id": svc["id"],
            "starts_at": slot["starts_at"],
            "ends_at": fake_end.isoformat(),
            "consent_confirmed": True,
        },
    )
    assert r_ok.status_code == 201, r_ok.text
    expected_end = start_dt + timedelta(minutes=svc["duration_minutes"])
    got_end = datetime.fromisoformat(r_ok.json()["ends_at"])
    if got_end.tzinfo is None:
        got_end = got_end.replace(tzinfo=UTC)
    assert got_end == expected_end.astimezone(UTC)


@pytest.mark.asyncio
async def test_public_booking_preserves_existing_lead_and_isolates_attempt_id(
    client: AsyncClient, db_session: AsyncSession
):
    existing = Lead(
        phone_e164="+919876501003",
        name="Original Name",
        email="original@example.com",
        stage=LeadStage.qualified,
    )
    db_session.add(existing)
    await db_session.commit()

    slots = (await client.get("/api/public/availability", params={"limit": 2})).json()
    r1 = await client.post(
        "/api/public/book",
        json={
            "name": "Different Name",
            "phone": "+919876501003",
            "email": "submitted@example.com",
            "starts_at": slots[0]["starts_at"],
            "consent_confirmed": True,
            "booking_attempt_id": "shared-attempt-123",
        },
    )
    assert r1.status_code == 201, r1.text

    await db_session.refresh(existing)
    assert existing.name == "Original Name"
    assert existing.email == "original@example.com"

    fups = (await db_session.execute(select(FollowUp).where(FollowUp.lead_id == existing.id))).scalars().all()
    assert len(fups) >= 1

    # Different person reusing same booking_attempt_id must NOT get r1's appointment
    r2 = await client.post(
        "/api/public/book",
        json={
            "name": "Second Person",
            "phone": "+919876501004",
            "email": "second@example.com",
            "starts_at": slots[1]["starts_at"],
            "consent_confirmed": True,
            "booking_attempt_id": "shared-attempt-123",
        },
    )
    assert r2.status_code == 201, r2.text
    assert r2.json()["appointment_id"] != r1.json()["appointment_id"]


@pytest.mark.asyncio
async def test_staff_booking_and_reschedule_reject_past_and_unreasonable_durations(
    client: AsyncClient,
):
    h = await login_headers(client, "admin@test.com", "AdminPass!123")
    lead = (await client.post("/api/leads", headers=h, json={"phone": "9876501005", "name": "Staff Test"})).json()
    slot = (await client.get("/api/appointments/availability", headers=h, params={"limit": 1})).json()[0]

    # Past booking rejected
    past = datetime.now(UTC) - timedelta(hours=1)
    r_past = await client.post(
        "/api/appointments",
        headers=h,
        json={"lead_id": lead["id"], "starts_at": past.isoformat(), "attendee_email": "s@example.com"},
    )
    assert r_past.status_code == 400

    # Unreasonable duration (> 8h) rejected
    start_dt = datetime.fromisoformat(slot["starts_at"])
    r_long = await client.post(
        "/api/appointments",
        headers=h,
        json={
            "lead_id": lead["id"],
            "starts_at": start_dt.isoformat(),
            "ends_at": (start_dt + timedelta(hours=12)).isoformat(),
            "attendee_email": "s@example.com",
        },
    )
    assert r_long.status_code == 400

    # Valid booking
    ok = await client.post(
        "/api/appointments",
        headers=h,
        json={"lead_id": lead["id"], "starts_at": start_dt.isoformat(), "attendee_email": "s@example.com"},
    )
    assert ok.status_code == 201
    appt_id = ok.json()["id"]

    # Reschedule to past rejected
    r_res_past = await client.post(
        f"/api/appointments/{appt_id}/reschedule",
        headers=h,
        json={"starts_at": past.isoformat()},
    )
    assert r_res_past.status_code == 400

    # Reschedule with > 8h duration rejected
    r_res_long = await client.post(
        f"/api/appointments/{appt_id}/reschedule",
        headers=h,
        json={
            "starts_at": (start_dt + timedelta(days=1)).isoformat(),
            "ends_at": (start_dt + timedelta(days=1, hours=10)).isoformat(),
        },
    )
    assert r_res_long.status_code == 400
