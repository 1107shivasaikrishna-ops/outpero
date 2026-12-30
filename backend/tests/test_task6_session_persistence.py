from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.core import AgentEngine
from app.db.models import AgentSessionRecord
from app.services.calendar_service import get_mock_calendar
from app.services.crm_service import apply_retention_cleanup, erase_lead_pii
from app.services.email_service import get_mock_email


@pytest.mark.asyncio
async def test_session_survives_engine_restart_and_second_process(db_session: AsyncSession):
    engine1 = AgentEngine(calendar_provider=get_mock_calendar(), email_provider=get_mock_email())
    session, _, _ = await engine1.start_session(db_session, phone="+919876506001", language="en-IN")
    await engine1.handle_message(db_session, session.session_id, "My name is Priya")

    # Simulate restart / second worker process with empty in-memory state
    engine2 = AgentEngine(calendar_provider=get_mock_calendar(), email_provider=get_mock_email())
    r2 = await engine2.handle_message(
        db_session, session.session_id, "I need a consultation, email priya@test.com"
    )
    assert r2.state == "offer_slots"
    r3 = await engine2.handle_message(db_session, session.session_id, "1")
    assert r3.state == "await_readback_yes"
    r4 = await engine2.handle_message(db_session, session.session_id, "Yes")
    assert r4.state == "booked"
    assert r4.appointment is not None


@pytest.mark.asyncio
async def test_concurrent_messages_do_not_corrupt_session_state(db_session: AsyncSession):
    engine = AgentEngine(calendar_provider=get_mock_calendar(), email_provider=get_mock_email())
    session, _, _ = await engine.start_session(db_session, phone="+919876506002", language="en-IN")

    r1, r2 = await asyncio.gather(
        engine.handle_message(db_session, session.session_id, "My name is Vikram"),
        engine.handle_message(db_session, session.session_id, "My email is vikram@test.com"),
    )
    assert r1.reply
    assert r2.reply

    rec = (
        await db_session.execute(
            select(AgentSessionRecord).where(AgentSessionRecord.session_id == session.session_id)
        )
    ).scalar_one()
    # Both user turns + both assistant replies + initial greeting = 5 turns
    loaded = engine._deserialize_session(rec.state_json)
    assert len(loaded.history) == 5
    assert loaded.name == "Vikram"
    assert loaded.email == "vikram@test.com"


@pytest.mark.asyncio
async def test_expired_session_rejected_and_cleaned_up_by_retention_and_erasure(
    db_session: AsyncSession,
):
    engine = AgentEngine(calendar_provider=get_mock_calendar(), email_provider=get_mock_email())
    s1, _, lead1 = await engine.start_session(db_session, phone="+919876506003", language="en-IN")
    s2, _, _ = await engine.start_session(db_session, phone="+919876506004", language="en-IN")

    # Expire s2
    rec2 = (
        await db_session.execute(
            select(AgentSessionRecord).where(AgentSessionRecord.session_id == s2.session_id)
        )
    ).scalar_one()
    rec2.expires_at = datetime.now(UTC) - timedelta(minutes=5)
    await db_session.commit()

    with pytest.raises(KeyError):
        await engine.handle_message(db_session, s2.session_id, "Hello")

    cleanup = await apply_retention_cleanup(db_session)
    assert cleanup["sessions_deleted"] >= 1

    # Erase lead1 -> its session record is also deleted
    await erase_lead_pii(db_session, lead1)
    await db_session.commit()
    remaining = (
        await db_session.execute(
            select(AgentSessionRecord).where(AgentSessionRecord.session_id == s1.session_id)
        )
    ).scalar_one_or_none()
    assert remaining is None
