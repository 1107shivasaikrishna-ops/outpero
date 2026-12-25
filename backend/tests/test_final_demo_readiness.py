from __future__ import annotations

import pytest
from httpx import AsyncClient

from app.core.config import Settings, get_settings
from tests.conftest import login_headers


@pytest.mark.asyncio
async def test_business_name_ekatha_apps_and_no_placeholder(client: AsyncClient):
    assert Settings.model_fields["business_name"].default == "Ekatha Apps"
    biz = get_settings().business_name
    assert "your business name" not in biz.lower()
    h = await login_headers(client, "admin@test.com", "AdminPass!123")

    start = (await client.post("/api/chat/start", headers=h, json={"phone": "9876598001"})).json()
    assert biz.lower() in start["reply"].lower()
    assert "your business name" not in start["reply"].lower()
    sid = start["session_id"]

    # General question about why email is needed does not increment stuck_count
    why = (
        await client.post("/api/chat/message", headers=h, json={"session_id": sid, "message": "Why do you need my email?"})
    ).json()
    assert why["stuck_count"] == 0
    assert "email" in why["reply"].lower()
    assert "your business name" not in why["reply"].lower()

    await client.post(
        "/api/chat/message",
        headers=h,
        json={"session_id": sid, "message": "My name is Kavya, need consultation, kavya@example.com"},
    )
    await client.post("/api/chat/message", headers=h, json={"session_id": sid, "message": "1"})
    booked = (await client.post("/api/chat/message", headers=h, json={"session_id": sid, "message": "yes"})).json()
    assert booked["state"] == "booked"
    assert "your business name" not in booked["reply"].lower()

    thanks = (await client.post("/api/chat/message", headers=h, json={"session_id": sid, "message": "thanks"})).json()
    assert biz.lower() in thanks["reply"].lower()
    assert "your business name" not in thanks["reply"].lower()

    bye = (await client.post("/api/chat/message", headers=h, json={"session_id": sid, "message": "bye"})).json()
    assert bye["state"] == "ended"
    assert biz.lower() in bye["reply"].lower()
    assert "your business name" not in bye["reply"].lower()


@pytest.mark.asyncio
async def test_natural_date_time_queries_preserve_info_and_use_real_slots(client: AsyncClient):
    h = await login_headers(client, "admin@test.com", "AdminPass!123")
    start = (await client.post("/api/chat/start", headers=h, json={"phone": "9876598002"})).json()
    sid = start["session_id"]

    offer = (
        await client.post(
            "/api/chat/message",
            headers=h,
            json={"session_id": sid, "message": "My name is Rohan, need consultation, rohan@example.com"},
        )
    ).json()
    assert offer["state"] == "offer_slots"
    assert len(offer["offered_slots"]) >= 1

    for query in [
        "Why not Saturday at 10:30?",
        "Can I come at 11 AM?",
        "Do you have an earlier appointment?",
        "What about Monday morning?",
    ]:
        resp = (await client.post("/api/chat/message", headers=h, json={"session_id": sid, "message": query})).json()
        assert resp["state"] == "offer_slots", f"Unexpected state for {query}: {resp}"
        assert resp["stuck_count"] == 0, f"Incremented stuck_count on {query}"
        assert resp["handover_triggered"] is False
        assert len(resp["offered_slots"]) >= 1

    # Pick slot 1 and confirm -> booking succeeds with customer details preserved
    readback = (await client.post("/api/chat/message", headers=h, json={"session_id": sid, "message": "1"})).json()
    assert readback["state"] == "await_readback_yes"
    assert "rohan" in readback["reply"].lower()
    assert "rohan@example.com" in readback["reply"].lower()

    booked = (await client.post("/api/chat/message", headers=h, json={"session_id": sid, "message": "yes"})).json()
    assert booked["state"] == "booked"
    assert booked["appointment"]["attendee_email"] == "rohan@example.com"
