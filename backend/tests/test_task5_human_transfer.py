from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.core import AgentEngine, is_human_handover_request
from app.services.calendar_service import get_mock_calendar
from app.services.email_service import get_mock_email


@pytest.mark.parametrize(
    "phrase",
    [
        "Booking for one person",
        "I work as a manager",
        "I am a staff member at a school",
        "Is there a human resources department?",
        "This appointment is for another person",
        "एक व्यक्ति के लिए बुकिंग",
        "मैं मैनेजर हूँ",
        "ఒక వ్యక్తి కోసం బుకింగ్",
    ],
)
def test_non_transfer_phrases_do_not_trigger_handover(phrase: str):
    assert is_human_handover_request(phrase) is False


@pytest.mark.parametrize(
    "phrase",
    [
        "I want to talk to a human",
        "Connect me to a manager please",
        "Transfer me to a representative",
        "Let me speak to a real person",
        "Can I talk to your staff?",
        "మనిషితో మాట్లాడాలి",
        "మేనేజర్‌తో మాట్లాడాలి",
        "ఏజెంట్ కావాలి",
        "मुझे इंसान से बात करनी है",
        "मैनेजर से बात कराओ",
        "एजेंट से कनेक्ट करो",
    ],
)
def test_real_handover_requests_trigger_in_all_three_languages(phrase: str):
    assert is_human_handover_request(phrase) is True


@pytest.mark.asyncio
async def test_booking_for_one_person_continues_booking_without_handover(db_session: AsyncSession):
    engine = AgentEngine(calendar_provider=get_mock_calendar(), email_provider=get_mock_email())
    session, _, _ = await engine.start_session(db_session, phone="+919876504001", language="en-IN")

    r1 = await engine.handle_message(db_session, session.session_id, "My name is Meera, I work as a manager")
    assert r1.handover_triggered is False
    assert r1.state != "handed_over"

    r2 = await engine.handle_message(
        db_session, session.session_id, "Booking for one person, consultation, meera@test.com"
    )
    assert r2.handover_triggered is False
    assert r2.state == "offer_slots"
