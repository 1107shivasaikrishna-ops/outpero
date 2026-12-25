from __future__ import annotations

import pytest
from httpx import AsyncClient

from app.services.email_service import get_mock_email
from tests.conftest import login_headers


@pytest.mark.asyncio
async def test_post_booking_acknowledgements_goodbye_and_end_session(client: AsyncClient):
    h = await login_headers(client, "admin@test.com", "AdminPass!123")
    start = (await client.post("/api/chat/start", headers=h, json={"phone": "9876597001"})).json()
    sid = start["session_id"]

    await client.post(
        "/api/chat/message",
        headers=h,
        json={"session_id": sid, "message": "My name is Bhuvanesh, need consultation, bhuv@example.com"},
    )
    await client.post("/api/chat/message", headers=h, json={"session_id": sid, "message": "1"})
    booked = (await client.post("/api/chat/message", headers=h, json={"session_id": sid, "message": "yes"})).json()
    assert booked["state"] == "booked"
    assert booked["lead_stage"] == "booked"
    appt_id = booked["appointment"]["id"]

    # "ok" after booking -> no new slots offered, no handover
    ok_resp = (await client.post("/api/chat/message", headers=h, json={"session_id": sid, "message": "ok"})).json()
    assert ok_resp["state"] == "booked"
    assert ok_resp["offered_slots"] == []
    assert ok_resp["handover_triggered"] is False

    # "thanks" after booking -> natural thank you, no collect_info restart
    thx_resp = (await client.post("/api/chat/message", headers=h, json={"session_id": sid, "message": "thanks"})).json()
    assert thx_resp["state"] == "booked"
    assert "bhuvanesh" in thx_resp["reply"].lower()
    assert thx_resp["handover_triggered"] is False

    # "finished" -> polite goodbye, state=ended, NO handover
    fin_resp = (await client.post("/api/chat/message", headers=h, json={"session_id": sid, "message": "finished"})).json()
    assert fin_resp["state"] == "ended"
    assert fin_resp["handover_triggered"] is False
    assert "goodbye" in fin_resp["reply"].lower()

    # Further message to ended session is rejected (409)
    after_end = await client.post("/api/chat/message", headers=h, json={"session_id": sid, "message": "hello?"})
    assert after_end.status_code == 409

    # Original appointment preserved
    appts = (await client.get("/api/appointments", headers=h, params={"q": "Bhuvanesh"})).json()
    assert len(appts) == 1
    assert appts[0]["id"] == appt_id


@pytest.mark.asyncio
async def test_explicit_new_booking_after_booked_and_end_before_booking(client: AsyncClient):
    h = await login_headers(client, "admin@test.com", "AdminPass!123")

    # 1. End conversation BEFORE booking -> lead_stage is NOT booked
    s_early = (await client.post("/api/chat/start", headers=h, json={"phone": "9876597002"})).json()
    end_res = await client.post(f"/api/chat/{s_early['session_id']}/end", headers=h)
    assert end_res.status_code == 200
    assert end_res.json()["status"] == "completed"
    lead_early = (await client.get(f"/api/leads/{s_early['lead_id']}", headers=h)).json()
    assert lead_early["stage"] != "booked"

    # 2. Book first appointment, then explicitly ask to book another
    s2 = (await client.post("/api/chat/start", headers=h, json={"phone": "9876597003"})).json()
    sid2 = s2["session_id"]
    await client.post(
        "/api/chat/message",
        headers=h,
        json={"session_id": sid2, "message": "My name is Teja, need consultation, teja@example.com"},
    )
    await client.post("/api/chat/message", headers=h, json={"session_id": sid2, "message": "1"})
    b1 = (await client.post("/api/chat/message", headers=h, json={"session_id": sid2, "message": "yes"})).json()
    assert b1["state"] == "booked"

    ask_new = (
        await client.post(
            "/api/chat/message",
            headers=h,
            json={"session_id": sid2, "message": "I want to book another appointment"},
        )
    ).json()
    assert ask_new["state"] == "await_new_booking_confirm"

    confirm_new = (
        await client.post("/api/chat/message", headers=h, json={"session_id": sid2, "message": "yes"})
    ).json()
    assert confirm_new["state"] == "collect_info"


@pytest.mark.asyncio
async def test_global_goodbye_in_every_stage_and_false_terminations(client: AsyncClient):
    h = await login_headers(client, "admin@test.com", "AdminPass!123")

    # 1. Goodbye before name collection
    s1 = (await client.post("/api/chat/start", headers=h, json={"phone": "9876597010"})).json()["session_id"]
    g1 = (await client.post("/api/chat/message", headers=h, json={"session_id": s1, "message": "bye"})).json()
    assert g1["state"] == "ended"
    assert g1["handover_triggered"] is False
    assert g1["appointment"] is None
    assert (await client.post("/api/chat/message", headers=h, json={"session_id": s1, "message": "hi"})).status_code == 409

    # 2. Goodbye after name collection ("hi" -> "krishns" -> "bye")
    s2 = (await client.post("/api/chat/start", headers=h, json={"phone": "9876597011"})).json()["session_id"]
    await client.post("/api/chat/message", headers=h, json={"session_id": s2, "message": "hi"})
    await client.post("/api/chat/message", headers=h, json={"session_id": s2, "message": "krishns"})
    g2 = (await client.post("/api/chat/message", headers=h, json={"session_id": s2, "message": "bye"})).json()
    assert g2["state"] == "ended"
    assert g2["handover_triggered"] is False

    # 3. Explicit "end conversation" while awaiting email
    s3 = (await client.post("/api/chat/start", headers=h, json={"phone": "9876597012"})).json()["session_id"]
    await client.post(
        "/api/chat/message", headers=h, json={"session_id": s3, "message": "My name is Priya, need consultation"}
    )
    g3 = (
        await client.post("/api/chat/message", headers=h, json={"session_id": s3, "message": "end conversation"})
    ).json()
    assert g3["state"] == "ended"
    assert g3["handover_triggered"] is False

    # 4. Goodbye during await_readback_yes
    s4 = (await client.post("/api/chat/start", headers=h, json={"phone": "9876597013"})).json()["session_id"]
    await client.post(
        "/api/chat/message",
        headers=h,
        json={"session_id": s4, "message": "My name is Maya, need consultation, maya@example.com"},
    )
    await client.post("/api/chat/message", headers=h, json={"session_id": s4, "message": "1"})
    g4 = (await client.post("/api/chat/message", headers=h, json={"session_id": s4, "message": "good bye"})).json()
    assert g4["state"] == "ended"
    assert g4["appointment"] is None

    # 5. False termination & cancellation phrases must NOT end the session
    s5 = (await client.post("/api/chat/start", headers=h, json={"phone": "9876597014"})).json()["session_id"]
    for msg in [
        "I don't want to end the conversation yet.",
        "Can I end the conversation after booking?",
        "How do I finish my booking?",
        "I want to cancel an appointment",
    ]:
        resp = (await client.post("/api/chat/message", headers=h, json={"session_id": s5, "message": msg})).json()
        assert resp["state"] != "ended", f"False termination on: {msg}"


@pytest.mark.asyncio
async def test_email_status_questions_and_safe_retry_after_booking(client: AsyncClient):
    h = await login_headers(client, "admin@test.com", "AdminPass!123")
    mail = get_mock_email()

    s1 = (await client.post("/api/chat/start", headers=h, json={"phone": "9876597020"})).json()["session_id"]
    await client.post(
        "/api/chat/message",
        headers=h,
        json={"session_id": s1, "message": "My name is Arun, need consultation, arun@example.com"},
    )
    await client.post("/api/chat/message", headers=h, json={"session_id": s1, "message": "1"})

    mail.fail_next_send = "Resend API error 403"
    booked = (await client.post("/api/chat/message", headers=h, json={"session_id": s1, "message": "yes"})).json()
    assert booked["state"] == "booked"
    assert booked["appointment"]["email_status"] == "failed"
    appt_id = booked["appointment"]["id"]

    # Ask "When do I get mail?" -> must NOT claim email was sent
    q_fail = (
        await client.post("/api/chat/message", headers=h, json={"session_id": s1, "message": "When do I get mail?"})
    ).json()
    assert "could not be sent" in q_fail["reply"].lower()
    assert "was successfully sent" not in q_fail["reply"].lower()

    # Retry fails once -> honest follow-up message
    mail.fail_next_send = "Resend API error 403"
    r_fail = (
        await client.post(
            "/api/chat/message", headers=h, json={"session_id": s1, "message": "Can you resend the email?"}
        )
    ).json()
    assert "could not be sent" in r_fail["reply"].lower()

    # Retry succeeds -> sends once without creating a second appointment
    r_ok = (
        await client.post(
            "/api/chat/message", headers=h, json={"session_id": s1, "message": "Please send my confirmation again"}
        )
    ).json()
    assert "resent" in r_ok["reply"].lower()
    assert mail.send_call_count == 1

    # Duplicate resend after already sent -> does NOT send again
    r_dup = (
        await client.post(
            "/api/chat/message", headers=h, json={"session_id": s1, "message": "Can you resend the email?"}
        )
    ).json()
    assert "already sent" in r_dup["reply"].lower()
    assert mail.send_call_count == 1

    # Status question now reports sent + spam folder check
    q_sent = (
        await client.post(
            "/api/chat/message", headers=h, json={"session_id": s1, "message": "Did you send my confirmation?"}
        )
    ).json()
    assert "successfully sent" in q_sent["reply"].lower()
    assert "spam" in q_sent["reply"].lower()

    appts = (await client.get("/api/appointments", headers=h, params={"q": "Arun"})).json()
    assert len(appts) == 1
    assert appts[0]["id"] == appt_id
