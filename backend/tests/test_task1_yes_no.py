from __future__ import annotations

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.core import AgentEngine, is_clear_no, is_clear_yes
from app.db.models import Appointment, Lead, LeadStage
from app.services.calendar_service import get_mock_calendar
from app.services.email_service import get_mock_email


@pytest.mark.parametrize(
    "phrase",
    [
        "yes",
        "Yes, please book it",
        "yeah",
        "yep",
        "sure",
        "confirm",
        "ok book",
        "go ahead",
        "avunu",
        "అవును",
        "సరే",
        "haan",
        "han",
        "ji",
        "हाँ",
        "हां",
        "जी",
        "बिल्कुल",
    ],
)
def test_clear_yes_phrases(phrase: str):
    assert is_clear_yes(phrase) is True
    assert is_clear_no(phrase) is False


@pytest.mark.parametrize(
    "phrase",
    [
        "I am not sure",
        "not sure",
        "don't confirm it",
        "do not confirm",
        "don't book it",
        "never confirm",
        "maybe",
        "perhaps",
        "let me think",
        "yes but maybe later",
        "yes if it is free",
        "haan shayad",
        "avunu kani",
        "no",
        "nope",
        "नहीं",
        "ना",
        "కాదు",
        "వద్దు",
        # Words containing 'ना' or 'na' inside longer words must NOT match as NO
        "खाना",
        "बताना",
        "अपना नाम",
    ],
)
def test_ambiguous_negative_or_conditional_phrases_are_not_clear_yes(phrase: str):
    assert is_clear_yes(phrase) is False


@pytest.mark.parametrize(
    "word",
    [
        "खाना",
        "बताना",
        "अपना नाम",
        "banana",
        "kiran",
    ],
)
def test_no_word_boundaries_do_not_match_inside_words(word: str):
    assert is_clear_no(word) is False


@pytest.mark.asyncio
async def test_readback_does_not_book_on_unsure_or_negated_yes(db_session: AsyncSession):
    engine = AgentEngine(calendar_provider=get_mock_calendar(), email_provider=get_mock_email())
    session, _, _ = await engine.start_session(db_session, phone="+919876540001", language="en-IN")

    await engine.handle_message(db_session, session.session_id, "My name is Asha")
    await engine.handle_message(db_session, session.session_id, "I want a consultation, email is asha@test.com")
    r_slot = await engine.handle_message(db_session, session.session_id, "1")
    assert r_slot.state == "await_readback_yes"

    # Unsure phrase must NOT book, and clear yes on next turn books
    res = await engine.handle_message(db_session, session.session_id, "I am not sure")
    assert res.appointment is None
    assert res.state == "await_readback_yes"

    res_ok = await engine.handle_message(db_session, session.session_id, "Yes, confirm")
    assert res_ok.state == "booked"
    assert res_ok.appointment is not None

    # Test negated and conditional phrases in fresh sessions
    for idx, bad in enumerate(("don't confirm it", "yes if morning is free"), start=2):
        s2, _, _ = await engine.start_session(db_session, phone=f"+91987654000{idx}", language="en-IN")
        await engine.handle_message(db_session, s2.session_id, "My name is Asha")
        await engine.handle_message(db_session, s2.session_id, "I want a consultation, email is asha@test.com")
        r2 = await engine.handle_message(db_session, s2.session_id, "1")
        assert r2.state == "await_readback_yes"
        r_bad = await engine.handle_message(db_session, s2.session_id, bad)
        assert r_bad.appointment is None
        assert r_bad.state != "booked"

    appts = (await db_session.execute(select(Appointment))).scalars().all()
    assert len(appts) == 1


@pytest.mark.asyncio
async def test_identity_and_new_booking_confirm_reject_unsure(db_session: AsyncSession):
    lead = Lead(phone_e164="+919876540002", name="Ravi", stage=LeadStage.contacted)
    db_session.add(lead)
    await db_session.commit()

    engine = AgentEngine(calendar_provider=get_mock_calendar(), email_provider=get_mock_email())
    session, _, _ = await engine.start_session(db_session, phone="+919876540002", language="en-IN")
    assert session.identity_status == "awaiting_confirm"

    # Unsure should NOT confirm identity
    await engine.handle_message(db_session, session.session_id, "I am not sure")
    s_cur = engine.get_session(session.session_id)
    assert s_cur is not None
    assert s_cur.identity_status != "confirmed"

    # Clear yes confirms identity
    await engine.handle_message(db_session, session.session_id, "Yes")
    s_cur = engine.get_session(session.session_id)
    assert s_cur is not None
    assert s_cur.identity_status == "confirmed"
