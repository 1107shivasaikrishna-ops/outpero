from __future__ import annotations

import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.agent.core import AgentEngine
from app.core.config import get_settings
from app.core.security import get_current_user
from app.db.models import Base, Service, User
from app.services.booking_service import SlotConflictError, book_appointment_idempotent, find_available_slots
from app.services.calendar_service import MockCalendarProvider
from app.services.crm_service import get_or_create_lead_by_phone
from app.services.email_service import MockEmailProvider

router = APIRouter(prefix="/api/agent-lab", tags=["agent-lab"])


class ProviderStatusItem(BaseModel):
    name: str
    provider: str
    status: str  # Mock | Configured | Not Configured
    detail: str


class ScenarioSummary(BaseModel):
    id: str
    category: str
    name: str
    description: str


class ScenarioRunRequest(BaseModel):
    scenario_id: str | None = None


class ScenarioRunResult(BaseModel):
    id: str
    category: str
    name: str
    passed: bool
    duration_ms: int
    final_state: str
    lead_stage: str
    appointment_status: str | None = None
    email_status: str | None = None
    error: str | None = None
    transcript: list[dict[str, str]] = []


@dataclass
class _ScenarioDef:
    id: str
    category: str
    name: str
    description: str
    runner: Callable[[AsyncSession, AgentEngine, MockCalendarProvider, MockEmailProvider], Awaitable[dict[str, Any]]]


async def _isolated_db() -> tuple[AsyncSession, Any]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", future=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    session = factory()
    session.add(
        Service(
            code="consultation",
            name="General Consultation",
            description="30-minute consultation",
            duration_minutes=30,
            price_inr=None,
            is_active=True,
        )
    )
    await session.commit()
    return session, engine


async def _scn_new_customer_booking(db: AsyncSession, eng: AgentEngine, cal: MockCalendarProvider, mail: MockEmailProvider):
    s, greeting, lead = await eng.start_session(db, phone="9876500101", language="en-IN")
    assert "Thanks for contacting" in greeting
    r1 = await eng.handle_message(db, s.session_id, "My name is Rahul, need consultation, rahul@example.com")
    assert r1.state == "offer_slots"
    r2 = await eng.handle_message(db, s.session_id, "1")
    assert r2.state == "await_readback_yes"
    r3 = await eng.handle_message(db, s.session_id, "yes")
    assert r3.state == "booked"
    assert r3.appointment is not None
    assert r3.appointment.email_status.value == "sent"
    return {
        "final_state": r3.state,
        "lead_stage": r3.lead_stage.value,
        "appointment_status": r3.appointment.status.value,
        "email_status": r3.appointment.email_status.value,
        "transcript": s.history,
    }


async def _scn_identity_question_no_invented_name(db: AsyncSession, eng: AgentEngine, _cal: MockCalendarProvider, _mail: MockEmailProvider):
    s, _g, _l = await eng.start_session(db, phone="9876500102", language="en-IN")
    r1 = await eng.handle_message(db, s.session_id, "Did I tell you my name is Shiva?")
    assert "haven't told me your name" in r1.reply.lower()
    r2 = await eng.handle_message(db, s.session_id, "My name is Rahul")
    assert "Rahul" in r2.reply
    assert r2.lead_stage.value != "booked"
    return {"final_state": r2.state, "lead_stage": r2.lead_stage.value, "transcript": s.history}


async def _scn_existing_profile_denial(db: AsyncSession, eng: AgentEngine, _cal: MockCalendarProvider, _mail: MockEmailProvider):
    lead, _ = await get_or_create_lead_by_phone(db, "9876500103")
    lead.name = "Shiva"
    await db.commit()

    s, greeting, _ = await eng.start_session(db, phone="9876500103", language="en-IN")
    assert "Are you Shiva?" in greeting
    r1 = await eng.handle_message(db, s.session_id, "No")
    assert "apologize" in r1.reply.lower()
    await eng.handle_message(db, s.session_id, "My name is Kiran")
    await db.refresh(lead)
    assert lead.name == "Shiva"
    return {"final_state": r1.state, "lead_stage": r1.lead_stage.value, "transcript": s.history}


async def _scn_customer_reuse_phone_formats(db: AsyncSession, eng: AgentEngine, _cal: MockCalendarProvider, _mail: MockEmailProvider):
    s1, _, l1 = await eng.start_session(db, phone="9876500104")
    s2, _, l2 = await eng.start_session(db, phone="+919876500104")
    assert l1.id == l2.id
    return {"final_state": s2.state, "lead_stage": l2.stage.value, "transcript": s1.history}


async def _scn_general_question_and_stuck_handover(db: AsyncSession, eng: AgentEngine, _cal: MockCalendarProvider, _mail: MockEmailProvider):
    s, _, _ = await eng.start_session(db, phone="9876500105")
    r1 = await eng.handle_message(db, s.session_id, "What are your opening hours?")
    assert "09:30" in r1.reply
    await eng.handle_message(db, s.session_id, "???")
    r3 = await eng.handle_message(db, s.session_id, "123")
    assert r3.handover_triggered is True
    assert r3.state == "handed_over"
    return {"final_state": r3.state, "lead_stage": r3.lead_stage.value, "transcript": s.history}


async def _scn_telugu_booking(db: AsyncSession, eng: AgentEngine, _cal: MockCalendarProvider, _mail: MockEmailProvider):
    s, greeting, _ = await eng.start_session(db, phone="9876500106", language="te-IN")
    assert "నమస్కారం" in greeting
    r1 = await eng.handle_message(db, s.session_id, "నా పేరు లక్ష్మీ, నాకు అపాయింట్‌మెంట్ కావాలి, lakshmi@example.com")
    assert r1.state == "offer_slots"
    await eng.handle_message(db, s.session_id, "1")
    r3 = await eng.handle_message(db, s.session_id, "అవును")
    assert r3.state == "booked"
    return {
        "final_state": r3.state,
        "lead_stage": r3.lead_stage.value,
        "appointment_status": r3.appointment.status.value if r3.appointment else None,
        "email_status": r3.appointment.email_status.value if r3.appointment else None,
        "transcript": s.history,
    }


async def _scn_hindi_booking(db: AsyncSession, eng: AgentEngine, _cal: MockCalendarProvider, _mail: MockEmailProvider):
    s, greeting, _ = await eng.start_session(db, phone="9876500107", language="hi-IN")
    assert "नमस्ते" in greeting
    r1 = await eng.handle_message(db, s.session_id, "मेरा नाम राजेश, मुझे अपॉइंटमेंट चाहिए, rajesh@example.com")
    assert r1.state == "offer_slots"
    await eng.handle_message(db, s.session_id, "1")
    r3 = await eng.handle_message(db, s.session_id, "हाँ")
    assert r3.state == "booked"
    return {
        "final_state": r3.state,
        "lead_stage": r3.lead_stage.value,
        "appointment_status": r3.appointment.status.value if r3.appointment else None,
        "email_status": r3.appointment.email_status.value if r3.appointment else None,
        "transcript": s.history,
    }


async def _scn_double_booking_and_idempotency(db: AsyncSession, _eng: AgentEngine, cal: MockCalendarProvider, mail: MockEmailProvider):
    l1, _ = await get_or_create_lead_by_phone(db, "9876500108")
    l2, _ = await get_or_create_lead_by_phone(db, "9876500109")
    slots = await find_available_slots(db, limit=1, calendar=cal)
    s_at, e_at, _ = slots[0]

    o1 = await book_appointment_idempotent(
        db, lead=l1, starts_at=s_at, ends_at=e_at, attendee_email="a@example.com",
        booking_attempt_id="lab-idem-1", calendar=cal, email_provider=mail,
    )
    o2 = await book_appointment_idempotent(
        db, lead=l1, starts_at=s_at, ends_at=e_at, attendee_email="a@example.com",
        booking_attempt_id="lab-idem-1", calendar=cal, email_provider=mail,
    )
    assert o1.appointment.id == o2.appointment.id
    assert cal.create_call_count == 1
    assert mail.send_call_count == 1

    conflict_raised = False
    try:
        await book_appointment_idempotent(
            db, lead=l2, starts_at=s_at, ends_at=e_at, attendee_email="b@example.com",
            booking_attempt_id="lab-idem-2", calendar=cal, email_provider=mail,
        )
    except SlotConflictError:
        conflict_raised = True
    assert conflict_raised
    return {
        "final_state": "verified",
        "lead_stage": l1.stage.value,
        "appointment_status": o1.appointment.status.value,
        "email_status": o1.appointment.email_status.value,
        "transcript": [],
    }


async def _scn_email_failure_honest_reporting(db: AsyncSession, _eng: AgentEngine, cal: MockCalendarProvider, mail: MockEmailProvider):
    lead, _ = await get_or_create_lead_by_phone(db, "9876500110")
    slots = await find_available_slots(db, limit=1, calendar=cal)
    s_at, e_at, _ = slots[0]
    mail.fail_next_send = "Simulated outage"
    out = await book_appointment_idempotent(
        db, lead=lead, starts_at=s_at, ends_at=e_at, attendee_email="c@example.com",
        booking_attempt_id="lab-mail-fail", calendar=cal, email_provider=mail,
    )
    assert out.email_ok is False
    assert out.appointment.email_status.value == "failed"
    assert "couldn't send" in out.user_message.lower()
    return {
        "final_state": "honest_failure",
        "lead_stage": lead.stage.value,
        "appointment_status": out.appointment.status.value,
        "email_status": out.appointment.email_status.value,
        "transcript": [],
    }


SCENARIOS: list[_ScenarioDef] = [
    _ScenarioDef("id_question", "Identity", "Identity Question (No Invented Name)", "Asks 'Did I tell you my name is Shiva?' and verifies honest apology + memory.", _scn_identity_question_no_invented_name),
    _ScenarioDef("id_denial", "Identity", "Existing Profile Denial (Shared Phone)", "Verifies agent asks confirmation, apologizes on 'No', and preserves stored profile.", _scn_existing_profile_denial),
    _ScenarioDef("id_reuse", "Identity", "Customer Phone Reuse (E.164)", "Calls with 9876500104 and +919876500104 reuse the exact same CRM lead.", _scn_customer_reuse_phone_formats),
    _ScenarioDef("conv_hours_handover", "Conversation", "General Question + 2-Strike Handover", "Answers business hours question first, then hands over after 2 unclear turns.", _scn_general_question_and_stuck_handover),
    _ScenarioDef("lang_en_book", "Language", "English Full Booking Flow", "Collects info, offers slots, reads back, and books only after 'yes'.", _scn_new_customer_booking),
    _ScenarioDef("lang_te_book", "Language", "Telugu (తెలుగు) Booking Flow", "Greets in Telugu, collects details, reads back, and books on 'అవును'.", _scn_telugu_booking),
    _ScenarioDef("lang_hi_book", "Language", "Hindi (हिन्दी) Booking Flow", "Greets in Hindi, collects details, reads back, and books on 'हाँ'.", _scn_hindi_booking),
    _ScenarioDef("book_idempotency", "Booking", "Idempotency & Double-Booking Guard", "Same booking_attempt_id returns original; different caller gets SlotConflictError.", _scn_double_booking_and_idempotency),
    _ScenarioDef("email_failure", "Email", "Email Failure Honest Reporting", "Simulated email failure marks status=failed and tells caller honestly.", _scn_email_failure_honest_reporting),
]


@router.get("/providers", response_model=list[ProviderStatusItem])
async def get_provider_status(_user: User = Depends(get_current_user)) -> list[ProviderStatusItem]:
    s = get_settings()
    gcal_ok = bool(
        s.google_service_account_json
        or s.google_service_account_file
        or (s.google_client_id and s.google_client_secret and s.google_refresh_token)
    )
    plivo_ok = bool(s.plivo_auth_id and s.plivo_auth_token and s.plivo_from_number)
    superfone_ok = bool(s.superfone_api_key and s.superfone_from_number)
    resend_ok = bool(s.resend_api_key and s.email_from and "yourdomain" not in s.email_from.lower())
    llm_ok = bool(s.groq_api_key or s.llm_api_key or s.sarvam_api_key)

    if s.telephony_provider == "mock":
        tel_status, tel_detail = "Mock", "Local mock (no real calls)"
    elif s.telephony_provider == "superfone":
        tel_status = "Configured" if superfone_ok else "Not Configured"
        tel_detail = f"Superfone SFVoPI · {s.superfone_from_number}" if s.superfone_from_number else "Superfone SFVoPI"
    else:
        tel_status, tel_detail = ("Configured" if plivo_ok else "Not Configured"), "Plivo India"

    return [
        ProviderStatusItem(
            name="Telephony",
            provider=s.telephony_provider,
            status=tel_status,
            detail=tel_detail,
        ),
        ProviderStatusItem(
            name="Voice STT / TTS",
            provider="sarvam",
            status="Configured" if s.sarvam_api_key else "Not Configured",
            detail=f"{s.sarvam_stt_model} + {s.sarvam_tts_model}" if s.sarvam_api_key else "Browser Web Speech fallback active",
        ),
        ProviderStatusItem(
            name="LLM",
            provider=s.llm_provider,
            status="Configured" if llm_ok else "Mock",
            detail=s.llm_model if llm_ok else "Deterministic EN/TE/HI engine active",
        ),
        ProviderStatusItem(
            name="Calendar",
            provider=s.google_calendar_provider,
            status="Mock" if s.google_calendar_provider == "mock" else ("Configured" if gcal_ok else "Not Configured"),
            detail=f"Timezone: {s.business_timezone}",
        ),
        ProviderStatusItem(
            name="Email",
            provider=s.email_provider,
            status="Mock" if s.email_provider == "mock" else ("Configured" if resend_ok else "Not Configured"),
            detail="Local mock outbox" if s.email_provider == "mock" else "Resend / Gmail API",
        ),
        ProviderStatusItem(
            name="Database",
            provider="sqlite" if s.database_url.startswith("sqlite") else "postgresql",
            status="Configured",
            detail="SQLite local" if s.database_url.startswith("sqlite") else "PostgreSQL 16",
        ),
    ]


@router.get("/scenarios", response_model=list[ScenarioSummary])
async def list_scenarios(_user: User = Depends(get_current_user)) -> list[ScenarioSummary]:
    return [ScenarioSummary(id=s.id, category=s.category, name=s.name, description=s.description) for s in SCENARIOS]


@router.post("/run", response_model=list[ScenarioRunResult])
async def run_scenarios(
    payload: ScenarioRunRequest | None = None,
    _user: User = Depends(get_current_user),
) -> list[ScenarioRunResult]:
    target_id = payload.scenario_id if payload else None
    selected = [s for s in SCENARIOS if not target_id or s.id == target_id]
    if target_id and not selected:
        raise HTTPException(status_code=404, detail="Scenario not found")

    results: list[ScenarioRunResult] = []
    for scn in selected:
        t0 = time.perf_counter()
        db, engine = await _isolated_db()
        cal = MockCalendarProvider()
        mail = MockEmailProvider()
        lab_engine = AgentEngine(calendar_provider=cal, email_provider=mail)
        try:
            data = await scn.runner(db, lab_engine, cal, mail)
            results.append(
                ScenarioRunResult(
                    id=scn.id,
                    category=scn.category,
                    name=scn.name,
                    passed=True,
                    duration_ms=int((time.perf_counter() - t0) * 1000),
                    final_state=str(data.get("final_state", "")),
                    lead_stage=str(data.get("lead_stage", "")),
                    appointment_status=data.get("appointment_status"),
                    email_status=data.get("email_status"),
                    transcript=data.get("transcript", []),
                )
            )
        except Exception as exc:
            results.append(
                ScenarioRunResult(
                    id=scn.id,
                    category=scn.category,
                    name=scn.name,
                    passed=False,
                    duration_ms=int((time.perf_counter() - t0) * 1000),
                    final_state="error",
                    lead_stage="unknown",
                    error=f"{type(exc).__name__}: {exc}",
                )
            )
        finally:
            await db.close()
            await engine.dispose()
    return results
