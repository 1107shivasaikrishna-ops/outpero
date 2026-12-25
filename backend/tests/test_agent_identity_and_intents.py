from __future__ import annotations

import pytest
from httpx import AsyncClient

from tests.conftest import login_headers


@pytest.mark.asyncio
async def test_no_invented_name_and_identity_confirmation_for_existing_profile(client: AsyncClient):
    h = await login_headers(client, "admin@test.com", "AdminPass!123")

    # Seed an existing CRM profile named Shiva (never admin's name)
    await client.post(
        "/api/leads",
        headers=h,
        json={"phone": "9876599001", "name": "Shiva", "email": "shiva@example.com"},
    )

    # 1. Existing phone calls: agent must NOT greet "Hello Shiva!" directly; must ask to confirm
    s = (await client.post("/api/chat/start", headers=h, json={"phone": "9876599001"})).json()
    assert "Are you Shiva?" in s["reply"]
    assert "Hello Shiva!" not in s["reply"]
    assert "Business Admin" not in s["reply"]
    # Stage must NOT be booked at the start of a new conversation
    assert s["lead_stage"] != "booked"

    # 2. Caller asks: "Did I tell my name is Shiva?" -> agent answers honestly and apologizes
    q = (
        await client.post(
            "/api/chat/message",
            headers=h,
            json={"session_id": s["session_id"], "message": "Did I tell my name is Shiva?"},
        )
    ).json()
    assert "haven't told me your name" in q["reply"].lower()
    assert "apologize" in q["reply"].lower()
    assert q["lead_stage"] != "booked"


@pytest.mark.asyncio
async def test_caller_denies_stored_name_and_preserves_existing_profile(client: AsyncClient):
    h = await login_headers(client, "admin@test.com", "AdminPass!123")
    lead = (
        await client.post(
            "/api/leads",
            headers=h,
            json={"phone": "9876599002", "name": "Shiva", "email": "shiva@example.com"},
        )
    ).json()

    s = (await client.post("/api/chat/start", headers=h, json={"phone": "9876599002"})).json()
    assert "Are you Shiva?" in s["reply"]

    # Caller denies suggested name
    deny = (
        await client.post("/api/chat/message", headers=h, json={"session_id": s["session_id"], "message": "No"})
    ).json()
    assert "apologize" in deny["reply"].lower()
    assert "call you" in deny["reply"].lower()

    # Caller gives their own name for this session
    given = (
        await client.post(
            "/api/chat/message",
            headers=h,
            json={"session_id": s["session_id"], "message": "My name is Kiran"},
        )
    ).json()
    assert given["lead_stage"] != "booked"

    # Stored lead identity "Shiva" was NOT overwritten by unverified family caller
    lead_after = (await client.get(f"/api/leads/{lead['id']}", headers=h)).json()
    assert lead_after["name"] == "Shiva"


@pytest.mark.asyncio
async def test_general_questions_and_stage_only_booked_after_booking(client: AsyncClient):
    h = await login_headers(client, "admin@test.com", "AdminPass!123")

    # Previously booked lead starts a new call -> stage must NOT stay stuck at booked
    prev = (await client.post("/api/leads", headers=h, json={"phone": "9876599003", "name": "Asha"})).json()
    await client.post(
        f"/api/leads/{prev['id']}/stage", headers=h, json={"to_stage": "booked", "reason": "Prior visit"}
    )

    s = (await client.post("/api/chat/start", headers=h, json={"phone": "9876599003"})).json()
    assert s["lead_stage"] == "contacted"

    # Confirm identity
    c = (
        await client.post("/api/chat/message", headers=h, json={"session_id": s["session_id"], "message": "yes"})
    ).json()
    assert "Asha" in c["reply"]
    assert c["lead_stage"] != "booked"

    # General question about business hours during collect_info -> answers hours before continuing
    hrs = (
        await client.post(
            "/api/chat/message",
            headers=h,
            json={"session_id": s["session_id"], "message": "What are your opening hours?"},
        )
    ).json()
    assert "09:30" in hrs["reply"]
    assert hrs["lead_stage"] != "booked"

    # Greeting-only "Hi" does NOT corrupt name on a new lead
    s_new = (await client.post("/api/chat/start", headers=h, json={"phone": "9876599004"})).json()
    hi_resp = (
        await client.post("/api/chat/message", headers=h, json={"session_id": s_new["session_id"], "message": "Hi"})
    ).json()
    assert "What service" in hi_resp["reply"] or "full name" in hi_resp["reply"]
    new_lead = (await client.get(f"/api/leads/{s_new['lead_id']}", headers=h)).json()
    assert new_lead["name"] is None
