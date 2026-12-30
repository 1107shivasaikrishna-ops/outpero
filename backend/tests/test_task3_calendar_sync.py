from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import AppointmentStatus, FollowUp
from app.services.calendar_service import get_mock_calendar
from tests.conftest import login_headers


@pytest.mark.asyncio
async def test_cancel_deletes_calendar_event_and_is_idempotent(client: AsyncClient, db_session: AsyncSession):
    h = await login_headers(client, "admin@test.com", "AdminPass!123")
    lead = (await client.post("/api/leads", headers=h, json={"phone": "9876502001", "name": "Cal Cancel"})).json()
    slot = (await client.get("/api/appointments/availability", headers=h, params={"limit": 1})).json()[0]

    booked = (
        await client.post(
            "/api/appointments",
            headers=h,
            json={"lead_id": lead["id"], "starts_at": slot["starts_at"], "attendee_email": "c1@example.com"},
        )
    ).json()
    event_id = booked["google_event_id"]
    assert event_id in get_mock_calendar().events

    # Cancel deletes the calendar event
    c1 = await client.post(f"/api/appointments/{booked['id']}/cancel", headers=h)
    assert c1.status_code == 200
    assert c1.json()["status"] == "cancelled"
    assert event_id not in get_mock_calendar().events

    # Repeating cancel is safe
    c2 = await client.post(f"/api/appointments/{booked['id']}/cancel", headers=h)
    assert c2.status_code == 200
    assert c2.json()["status"] == "cancelled"


@pytest.mark.asyncio
async def test_reschedule_updates_calendar_event_and_checks_external_conflicts(
    client: AsyncClient, db_session: AsyncSession
):
    h = await login_headers(client, "admin@test.com", "AdminPass!123")
    lead = (await client.post("/api/leads", headers=h, json={"phone": "9876502002", "name": "Cal Resched"})).json()
    slots = (await client.get("/api/appointments/availability", headers=h, params={"limit": 3})).json()

    booked = (
        await client.post(
            "/api/appointments",
            headers=h,
            json={"lead_id": lead["id"], "starts_at": slots[0]["starts_at"], "attendee_email": "c2@example.com"},
        )
    ).json()
    event_id = booked["google_event_id"]

    # Mark slot 1 busy externally
    from datetime import datetime
    s1 = datetime.fromisoformat(slots[1]["starts_at"])
    e1 = datetime.fromisoformat(slots[1]["ends_at"])
    get_mock_calendar().external_busy.append((s1, e1))

    # Reschedule into external busy slot must fail with 409
    r_conflict = await client.post(
        f"/api/appointments/{booked['id']}/reschedule",
        headers=h,
        json={"starts_at": slots[1]["starts_at"]},
    )
    assert r_conflict.status_code == 409

    # Reschedule into free slot 2 moves the calendar event
    r_ok = await client.post(
        f"/api/appointments/{booked['id']}/reschedule",
        headers=h,
        json={"starts_at": slots[2]["starts_at"]},
    )
    assert r_ok.status_code == 200, r_ok.text
    ev_start, ev_end, _ = get_mock_calendar().events[event_id]
    assert ev_start == datetime.fromisoformat(slots[2]["starts_at"])
    assert ev_end == ev_start + timedelta(minutes=30)


@pytest.mark.asyncio
async def test_cancel_and_reschedule_handle_calendar_failures_honestly(
    client: AsyncClient, db_session: AsyncSession
):
    h = await login_headers(client, "admin@test.com", "AdminPass!123")
    lead = (await client.post("/api/leads", headers=h, json={"phone": "9876502003", "name": "Cal Fail"})).json()
    slots = (await client.get("/api/appointments/availability", headers=h, params={"limit": 2})).json()

    booked = (
        await client.post(
            "/api/appointments",
            headers=h,
            json={"lead_id": lead["id"], "starts_at": slots[0]["starts_at"], "attendee_email": "c3@example.com"},
        )
    ).json()

    # Simulate update failure during reschedule
    cal = get_mock_calendar()
    cal.fail_next_update = "Google API 503"
    r_res = await client.post(
        f"/api/appointments/{booked['id']}/reschedule",
        headers=h,
        json={"starts_at": slots[1]["starts_at"]},
    )
    assert r_res.status_code == 200
    assert r_res.json()["status"] == AppointmentStatus.calendar_failed.value
    assert "Google API 503" in (r_res.json()["calendar_error"] or "")

    # Simulate delete failure during cancel
    cal.fail_next_delete = "Google delete 503"
    r_can = await client.post(f"/api/appointments/{booked['id']}/cancel", headers=h)
    assert r_can.status_code == 200
    assert r_can.json()["status"] == AppointmentStatus.cancelled.value
    assert "Google delete 503" in (r_can.json()["calendar_error"] or "")

    fups = (
        await db_session.execute(
            select(FollowUp).where(FollowUp.lead_id == uuid.UUID(booked["lead_id"]))
        )
    ).scalars().all()
    assert len(fups) >= 2
