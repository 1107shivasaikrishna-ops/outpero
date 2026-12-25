from __future__ import annotations

import pytest
from httpx import AsyncClient

from tests.conftest import login_headers


@pytest.mark.asyncio
async def test_english_agent_readback_required_and_books_on_yes(client: AsyncClient):
    h = await login_headers(client, "admin@test.com", "AdminPass!123")
    start = (await client.post("/api/chat/start", headers=h, json={"phone": "9876511111"})).json()
    sid = start["session_id"]
    assert "AI assistant" in start["reply"]

    # Provide name, requirement, and email in one natural sentence
    m1 = (
        await client.post(
            "/api/chat/message",
            headers=h,
            json={"session_id": sid, "message": "My name is Priya Reddy, need a consultation, priya@example.com"},
        )
    ).json()
    assert m1["state"] == "offer_slots"
    assert len(m1["offered_slots"]) >= 2

    # Choose slot 1 -> readback required (NOT booked yet!)
    m2 = (
        await client.post("/api/chat/message", headers=h, json={"session_id": sid, "message": "1"})
    ).json()
    assert m2["state"] == "await_readback_yes"
    assert "priya@example.com" in m2["reply"]
    assert m2["appointment"] is None

    # Say "yes" -> NOW it books and sends email
    m3 = (
        await client.post("/api/chat/message", headers=h, json={"session_id": sid, "message": "yes book it"})
    ).json()
    assert m3["state"] == "booked"
    assert m3["appointment"] is not None
    assert m3["appointment"]["status"] == "confirmed"
    assert m3["appointment"]["email_status"] == "sent"
    assert m3["lead_stage"] == "booked"


@pytest.mark.asyncio
async def test_telugu_and_hindi_flows_and_never_invents_prices(client: AsyncClient):
    h = await login_headers(client, "admin@test.com", "AdminPass!123")

    # Telugu flow
    te = (await client.post("/api/chat/start", headers=h, json={"phone": "9876522222", "language": "te-IN"})).json()
    assert "AI అసిస్టెంట్" in te["reply"]

    p = (
        await client.post(
            "/api/chat/message",
            headers=h,
            json={"session_id": te["session_id"], "message": "ధర ఎంత?"},
        )
    ).json()
    assert "₹" not in p["reply"]  # price_inr is NULL -> NEVER invent a price!

    t1 = (
        await client.post(
            "/api/chat/message",
            headers=h,
            json={
                "session_id": te["session_id"],
                "message": "నా పేరు లక్ష్మీ, నాకు అపాయింట్‌మెంట్ కావాలి, lakshmi@example.com",
            },
        )
    ).json()
    assert t1["state"] == "offer_slots"
    t2 = (
        await client.post("/api/chat/message", headers=h, json={"session_id": te["session_id"], "message": "1"})
    ).json()
    assert t2["state"] == "await_readback_yes"
    t3 = (
        await client.post("/api/chat/message", headers=h, json={"session_id": te["session_id"], "message": "అవును"})
    ).json()
    assert t3["state"] == "booked"

    # Hindi flow
    hi = (await client.post("/api/chat/start", headers=h, json={"phone": "9876533333", "language": "hi-IN"})).json()
    assert "AI असिस्टेंट" in hi["reply"]
    h1 = (
        await client.post(
            "/api/chat/message",
            headers=h,
            json={
                "session_id": hi["session_id"],
                "message": "मेरा नाम राजेश, मुझे अपॉइंटमेंट चाहिए, rajesh@example.com",
            },
        )
    ).json()
    assert h1["state"] == "offer_slots"
    h2 = (
        await client.post("/api/chat/message", headers=h, json={"session_id": hi["session_id"], "message": "2"})
    ).json()
    assert h2["state"] == "await_readback_yes"
    h3 = (
        await client.post("/api/chat/message", headers=h, json={"session_id": hi["session_id"], "message": "हाँ"})
    ).json()
    assert h3["state"] == "booked"


@pytest.mark.asyncio
async def test_handover_on_request_and_on_two_stuck_turns(client: AsyncClient):
    h = await login_headers(client, "admin@test.com", "AdminPass!123")

    # 1. Explicit request for human
    s1 = (await client.post("/api/chat/start", headers=h, json={"phone": "9876544444"})).json()
    r1 = (
        await client.post(
            "/api/chat/message", headers=h, json={"session_id": s1["session_id"], "message": "I want to talk to a human"}
        )
    ).json()
    assert r1["handover_triggered"] is True
    assert r1["state"] == "handed_over"

    # 2. Stuck twice -> automatic handover
    s2 = (await client.post("/api/chat/start", headers=h, json={"phone": "9876555555"})).json()
    u1 = (
        await client.post("/api/chat/message", headers=h, json={"session_id": s2["session_id"], "message": "???"})
    ).json()
    assert u1["stuck_count"] == 1
    assert u1["handover_triggered"] is False
    u2 = (
        await client.post("/api/chat/message", headers=h, json={"session_id": s2["session_id"], "message": "123"})
    ).json()
    assert u2["stuck_count"] == 2
    assert u2["handover_triggered"] is True
    assert u2["state"] == "handed_over"
