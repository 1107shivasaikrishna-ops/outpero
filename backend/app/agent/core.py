from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.llm_client import AGENT_TOOLS, detect_language, get_llm_client_and_model
from app.agent.prompts import (
    build_system_prompt,
    greeting_text,
    handover_text,
    readback_text,
)
from app.core.config import get_settings
from app.db.models import AgentSessionRecord, Appointment, Call, CallStatus, Lead, LeadStage, Service
from app.services.booking_service import (
    SlotConflictError,
    book_appointment_idempotent,
    find_available_slots,
)
from app.services.business_config import (
    format_hours_summary,
    get_business_tz,
    load_active_services,
    services_ground_truth_text,
)
from app.services.calendar_service import CalendarError
from app.services.crm_service import (
    append_transcript_turn,
    create_follow_up,
    estimate_call_cost_inr,
    get_or_create_lead_by_phone,
    transition_lead_stage,
)

logger = logging.getLogger(__name__)

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
HUMAN_RE = re.compile(
    r"\b(?:talk|speak|connect|transfer|hand\s*over|handover|put\s+me\s+through|pass\s+me|get\s+me|want|need)\b"
    r".*\b(?:human|real\s+person|live\s+agent|human\s+agent|representative|manager|staff|operator|someone|receptionist)\b"
    r"|^\s*(?:human|real\s+person|live\s+agent|representative|operator|customer\s+care|transfer\s+me|handover)\s*(?:please|now)?[!.\s]*$"
    r"|(?:మనిషి|ఏజెంట్|మేనేజర్|సిబ్బంది|రిప్రెజెంటేటివ్).*(?:మాట్లాడాలి|కలపండి|కావాలి|ఇవ్వండి)"
    r"|కస్టమర్ కేర్"
    r"|(?:इंसान|एजेंट|मैनेजर|स्टाफ|असली\s*व्यक्ति).*(?:बात\s*करनी|बात\s*करा|कनेक्ट|ट्रांसफर|मिला|चाहिए)"
    r"|कस्टमर\s*केयर",
    re.IGNORECASE,
)


def is_human_handover_request(text: str) -> bool:
    """Return True only when the caller is genuinely requesting a human/staff handover."""
    if not text or not text.strip():
        return False
    return bool(HUMAN_RE.search(text))
_WORD_CHARS = r"A-Za-z0-9_\u0900-\u0963\u0966-\u097F\u0C00-\u0C7F"
_WB_L = rf"(?<![{_WORD_CHARS}])"
_WB_R = rf"(?![{_WORD_CHARS}])"

YES_RE = re.compile(
    rf"{_WB_L}(?:yes|yeah|yep|yup|sure|confirm|confirmed|book it|go ahead|ok book|avunu|haan|han|ji"
    rf"|అవును|సరే|బుక్ చేయండి|నిర్ధారించు"
    rf"|हाँ|हां|जी|बिल्कुल|कन्फर्म|बुक करो|बुक कर दो){_WB_R}",
    re.IGNORECASE,
)
NO_RE = re.compile(
    rf"{_WB_L}(?:no|nope|cancel|change|wrong|nahi|ledu|vaddu|different time"
    rf"|కాదు|లేదు|వద్దు|మార్చు"
    rf"|नहीं|ना|गलत|बदल){_WB_R}",
    re.IGNORECASE,
)
UNSURE_OR_NEGATION_RE = re.compile(
    rf"{_WB_L}(?:not|no|nope|don't|do not|didn't|did not|won't|will not|can't|cannot|never|"
    rf"unsure|maybe|perhaps|probably|might|think|hold on|wait|but|however|except|unless|if|"
    rf"shayad|kani|aithe|emo|mat|"
    rf"ఏమో|తెలియదు|కానీ|అయితే|"
    rf"शायद|पता नहीं|लेकिन|मगर|अगर|मत){_WB_R}",
    re.IGNORECASE,
)


def is_clear_yes(text: str) -> bool:
    """Return True only for an unambiguous, unnegated, unconditional yes."""
    if not text or not text.strip():
        return False
    if NO_RE.search(text) or UNSURE_OR_NEGATION_RE.search(text):
        return False
    return bool(YES_RE.search(text))


def is_clear_no(text: str) -> bool:
    """Return True for a clear negative response without matching inside longer words."""
    if not text or not text.strip():
        return False
    return bool(NO_RE.search(text))
PRICE_RE = re.compile(
    r"\b(price|cost|fee|fees|charge|charges|rate|how much|kitna|entha)\b|ధర|ఎంత|ఫీజు|कीमत|कितना|फीस",
    re.IGNORECASE,
)
IDENTITY_QUESTION_RE = re.compile(
    r"\b(did i (?:tell|say|give)(?: you)? my name|how (?:do|did) you know my name|who am i|what is my name|what's my name)\b"
    r"|నా పేరు.*చెప్పానా|मेरा नाम.*बताया",
    re.IGNORECASE,
)
HOURS_RE = re.compile(
    r"\b(hours|timing|timings|open|opening|close|closing|schedule|working days|weekend)\b"
    r"|సమయం|ఎప్పుడు తెరిచి|समय|कब खुलता",
    re.IGNORECASE,
)
SERVICES_RE = re.compile(
    r"\b(what services|which services|services do you|what do you offer|help with)\b"
    r"|ఏ సేవలు|कौन सी सेवा",
    re.IGNORECASE,
)
CANCEL_RE = re.compile(
    r"\b(cancel|reschedule|postpone|change appointment|change my booking)\b"
    r"|రద్దు|మార్చాలి|रद्द|बदलना",
    re.IGNORECASE,
)
GREETING_ONLY_RE = re.compile(
    r"^(hi|hello|hey|hii|good morning|good afternoon|good evening|namaste|namaskaram|నమస్కారం|नमस्ते)[!.\s]*$",
    re.IGNORECASE,
)
ACK_RE = re.compile(
    r"^(ok|okay|k|kk|great|cool|awesome|nice|fine|sure|got it|alright|sounds good|perfect|సరే|ठीक है)[!.\s]*$",
    re.IGNORECASE,
)
THANKS_RE = re.compile(
    r"\b(thanks|thank you|thankyou|thx|tysm|appreciate it)\b|ధన్యవాదాలు|థాంక్స్|धन्यवाद|शुक्रिया",
    re.IGNORECASE,
)
GOODBYE_RE = re.compile(
    r"^(?:thank you[, ]+goodbye|thanks[, ]+bye|ok[, ]+bye|bye(?:\s*bye)?|goodbye|good\s*bye|"
    r"end\s+(?:this\s+)?(?:conversation|call)|stop(?:\s+conversation)?|that'?s\s+all|"
    r"i(?:\s+am|'m)\s+done|done|finished|finish|exit|no\s+more\s+help|"
    r"no\s+thanks|no\s+thank\s+you|"
    r"బై|అయిపోయింది|ఇంకేం\s+లేదు|अलविदा|बाय|हो\s+गया)[!.\s]*$",
    re.IGNORECASE,
)
FALSE_TERMINATION_RE = re.compile(
    r"\b(don't want to|do not want to|not yet|can i|how do i|before|after booking|not the call)\b|\?",
    re.IGNORECASE,
)
EMAIL_STATUS_Q_RE = re.compile(
    r"\b(when\s+(?:do|will)\s+i\s+(?:get|receive)\s+(?:my\s+)?(?:e?mail|confirmation)|"
    r"did\s+you\s+send\s+(?:my\s+)?(?:e?mail|confirmation)|"
    r"haven'?t\s+received\s+(?:my\s+)?(?:e?mail|confirmation)|"
    r"(?:e?mail|confirmation)\s+(?:hasn'?t|has\s+not|didn'?t)\s+arrived|"
    r"check\s+my\s+booking\s+e?mail)\b",
    re.IGNORECASE,
)
EMAIL_RESEND_RE = re.compile(
    r"\b(resend|send\s+(?:my\s+)?(?:e?mail|confirmation)\s+again|try\s+sending\s+(?:it\s+)?again|"
    r"retry\s+(?:the\s+)?e?mail)\b",
    re.IGNORECASE,
)
NEW_BOOKING_RE = re.compile(
    r"\b(book another|another appointment|second appointment|another service|new booking|schedule another|one more appointment|book one more)\b",
    re.IGNORECASE,
)
EXISTING_BOOKING_Q_RE = re.compile(
    r"\b(when is my appointment|my booking|appointment details|what did i book|which slot|what time is my)\b",
    re.IGNORECASE,
)
WHY_INFO_Q_RE = re.compile(
    r"\bwhy\b.*\b(email|e-mail|mail|phone|number|name)\b",
    re.IGNORECASE,
)
WEEKDAY_MAP = {
    "monday": 0, "mon": 0,
    "tuesday": 1, "tue": 1,
    "wednesday": 2, "wed": 2,
    "thursday": 3, "thu": 3,
    "friday": 4, "fri": 4,
    "saturday": 5, "sat": 5,
    "sunday": 6, "sun": 6,
}
TIME_QUERY_RE = re.compile(
    r"(?:\b(?:at|around|by|for)\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\b|\b(\d{1,2}):(\d{2})\s*(am|pm)?\b|\b(\d{1,2})\s*(am|pm)\b)",
    re.IGNORECASE,
)
PART_OF_DAY_RE = re.compile(r"\b(morning|afternoon|evening)\b", re.IGNORECASE)
EARLIER_RE = re.compile(r"\b(earlier|sooner|earliest)\b", re.IGNORECASE)
GREETING_WORDS = {"hi", "hello", "hey", "hii", "namaste", "namaskaram", "ok", "okay", "yes", "no", "test"}
DATE_ISO_RE = re.compile(r"\b(20\d{2}-\d{2}-\d{2})\b")
NAME_RE = re.compile(
    r"(?:my name is|i am|i'm|this is|call me|నా పేరు|मेरा नाम)\s+([A-Za-z\u0900-\u097F\u0C00-\u0C7F]+(?:\s+[A-Za-z\u0900-\u097F\u0C00-\u0C7F]+){0,2})",
    re.IGNORECASE,
)
NAME_STOPWORDS = {
    "and", "need", "want", "looking", "for", "my", "email", "booking", "book",
    "to", "here", "calling", "from", "the", "a", "an", "i",
    "not", "sure", "unsure", "maybe", "perhaps", "sorry", "busy", "fine", "good",
    "done", "finished", "ready", "confirmed", "confirm",
    "నాకు", "నా", "కావాలి", "ఈమెయిల్", "मुझे", "मेरा", "चाहिए", "ईमेल",
}
SLOT_CHOICE_RE = re.compile(r"\b([1-3]|first|second|third|one|two|three)\b", re.IGNORECASE)

WORD_TO_IDX = {"first": 1, "one": 1, "1": 1, "second": 2, "two": 2, "2": 2, "third": 3, "three": 3, "3": 3}


@dataclass
class AgentSession:
    session_id: str
    call_id: uuid.UUID
    lead_id: uuid.UUID
    phone_e164: str
    language: str = "en-IN"
    state: str = "collect_info"  # collect_info | offer_slots | await_readback_yes | booked | handed_over
    name: str | None = None
    stored_profile_name: str | None = None
    caller_provided_name: str | None = None
    caller_confirmed_name: str | None = None
    identity_status: str = "unverified"  # unverified | awaiting_confirm | confirmed | denied
    profile_denied: bool = False
    just_gave_name: bool = False
    email: str | None = None
    requirement: str | None = None
    service_id: uuid.UUID | None = None
    preferred_date: date | None = None
    offered_slots: list[tuple[datetime, datetime, str]] = field(default_factory=list)
    selected_slot: tuple[datetime, datetime, str] | None = None
    readback_confirmed: bool = False
    booking_succeeded: bool = False
    stuck_count: int = 0
    handover_triggered: bool = False
    appointment_id: uuid.UUID | None = None
    booking_attempt_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    history: list[dict[str, str]] = field(default_factory=list)


@dataclass
class AgentTurnResult:
    reply: str
    language: str
    state: str
    stuck_count: int
    handover_triggered: bool
    offered_slots: list[tuple[datetime, datetime, str]]
    appointment: Appointment | None
    lead_stage: LeadStage
    latency_ms: int
    call_id: uuid.UUID | None = None
    lead_id: uuid.UUID | None = None


SESSION_TTL = timedelta(hours=2)


class AgentEngine:
    """
    Shared conversation engine used identically by Phase 3 (text chat)
    and Phase 4 (Pipecat + Plivo phone calls).
    Enforces readback confirmation, grounded prices/slots, and 2-strike handover in code.
    """

    def __init__(self, *, calendar_provider=None, email_provider=None) -> None:
        self._sessions: dict[str, AgentSession] = {}
        self._session_locks: dict[str, asyncio.Lock] = {}
        self._calendar_provider = calendar_provider
        self._email_provider = email_provider

    def _lock_for(self, session_id: str) -> asyncio.Lock:
        lock = self._session_locks.get(session_id)
        if lock is None:
            lock = asyncio.Lock()
            self._session_locks[session_id] = lock
        return lock

    def _serialize_session(self, s: AgentSession) -> str:
        return json.dumps(
            {
                "session_id": s.session_id,
                "call_id": str(s.call_id),
                "lead_id": str(s.lead_id),
                "phone_e164": s.phone_e164,
                "language": s.language,
                "state": s.state,
                "name": s.name,
                "stored_profile_name": s.stored_profile_name,
                "caller_provided_name": s.caller_provided_name,
                "caller_confirmed_name": s.caller_confirmed_name,
                "identity_status": s.identity_status,
                "profile_denied": s.profile_denied,
                "just_gave_name": s.just_gave_name,
                "email": s.email,
                "requirement": s.requirement,
                "service_id": str(s.service_id) if s.service_id else None,
                "preferred_date": s.preferred_date.isoformat() if s.preferred_date else None,
                "offered_slots": [
                    [st.isoformat(), en.isoformat(), lbl] for st, en, lbl in s.offered_slots
                ],
                "selected_slot": (
                    [s.selected_slot[0].isoformat(), s.selected_slot[1].isoformat(), s.selected_slot[2]]
                    if s.selected_slot
                    else None
                ),
                "readback_confirmed": s.readback_confirmed,
                "booking_succeeded": s.booking_succeeded,
                "stuck_count": s.stuck_count,
                "handover_triggered": s.handover_triggered,
                "appointment_id": str(s.appointment_id) if s.appointment_id else None,
                "booking_attempt_id": s.booking_attempt_id,
                "history": s.history,
            }
        )

    def _deserialize_session(self, raw: str) -> AgentSession:
        d = json.loads(raw)
        return AgentSession(
            session_id=d["session_id"],
            call_id=uuid.UUID(d["call_id"]),
            lead_id=uuid.UUID(d["lead_id"]),
            phone_e164=d["phone_e164"],
            language=d.get("language", "en-IN"),
            state=d.get("state", "collect_info"),
            name=d.get("name"),
            stored_profile_name=d.get("stored_profile_name"),
            caller_provided_name=d.get("caller_provided_name"),
            caller_confirmed_name=d.get("caller_confirmed_name"),
            identity_status=d.get("identity_status", "unverified"),
            profile_denied=bool(d.get("profile_denied", False)),
            just_gave_name=bool(d.get("just_gave_name", False)),
            email=d.get("email"),
            requirement=d.get("requirement"),
            service_id=uuid.UUID(d["service_id"]) if d.get("service_id") else None,
            preferred_date=date.fromisoformat(d["preferred_date"]) if d.get("preferred_date") else None,
            offered_slots=[
                (datetime.fromisoformat(st), datetime.fromisoformat(en), lbl)
                for st, en, lbl in d.get("offered_slots", [])
            ],
            selected_slot=(
                (
                    datetime.fromisoformat(d["selected_slot"][0]),
                    datetime.fromisoformat(d["selected_slot"][1]),
                    d["selected_slot"][2],
                )
                if d.get("selected_slot")
                else None
            ),
            readback_confirmed=bool(d.get("readback_confirmed", False)),
            booking_succeeded=bool(d.get("booking_succeeded", False)),
            stuck_count=int(d.get("stuck_count", 0)),
            handover_triggered=bool(d.get("handover_triggered", False)),
            appointment_id=uuid.UUID(d["appointment_id"]) if d.get("appointment_id") else None,
            booking_attempt_id=d.get("booking_attempt_id") or uuid.uuid4().hex,
            history=list(d.get("history", [])),
        )

    async def _load_session_record(self, db: AsyncSession, session_id: str) -> AgentSessionRecord | None:
        q = select(AgentSessionRecord).where(AgentSessionRecord.session_id == session_id)
        try:
            if db.get_bind().dialect.name == "postgresql":
                q = q.with_for_update()
        except Exception:
            pass
        res = await db.execute(q)
        rec = res.scalar_one_or_none()
        if not rec:
            return None
        exp = rec.expires_at if rec.expires_at.tzinfo else rec.expires_at.replace(tzinfo=UTC)
        if exp < datetime.now(UTC):
            return None
        return rec

    def get_session(self, session_id: str) -> AgentSession | None:
        return self._sessions.get(session_id)

    async def start_session(
        self,
        db: AsyncSession,
        *,
        phone: str,
        language: str | None = None,
        provider: str = "chat",
        provider_call_uuid: str | None = None,
        request_uuid: str | None = None,
        existing_call_id: uuid.UUID | None = None,
        to_phone: str | None = None,
        direction: str = "inbound",
    ) -> tuple[AgentSession, str, Lead]:
        settings = get_settings()
        lead, is_new = await get_or_create_lead_by_phone(
            db,
            phone,
            source="chat_test" if provider == "chat" else "inbound_call",
            preferred_language=language or "en-IN",
        )
        if is_new or lead.stage in (
            LeadStage.new,
            LeadStage.booked,
            LeadStage.completed,
            LeadStage.won,
            LeadStage.lost,
        ):
            await transition_lead_stage(
                db,
                lead,
                LeadStage.contacted,
                changed_by_type="agent",
                reason="New inbound/chat session started",
            )

        call: Call | None = None
        if existing_call_id is not None:
            call = (await db.execute(select(Call).where(Call.id == existing_call_id))).scalar_one_or_none()
        if not call and provider_call_uuid:
            call = (
                await db.execute(select(Call).where(Call.provider_call_uuid == provider_call_uuid))
            ).scalar_one_or_none()
        if not call and request_uuid:
            call = (
                await db.execute(select(Call).where(Call.provider_call_uuid == request_uuid))
            ).scalar_one_or_none()

        if call:
            if provider_call_uuid:
                call.provider_call_uuid = provider_call_uuid
            call.status = CallStatus.in_progress
            call.language_detected = language or call.language_detected or lead.preferred_language
        else:
            call = Call(
                lead_id=lead.id,
                provider=provider,
                provider_call_uuid=provider_call_uuid,
                direction=direction,
                from_phone=lead.phone_e164 if direction == "inbound" else (to_phone or settings.plivo_from_number or "+918000000000"),
                to_phone=(to_phone or settings.plivo_from_number or "+918000000000") if direction == "inbound" else lead.phone_e164,
                status=CallStatus.in_progress,
                language_detected=language or lead.preferred_language,
            )
            db.add(call)
        await db.flush()

        # Record upfront disclosure consent marker ONLY when disclosure is actually shown/spoken
        disclosure_enabled = settings.disclosure_recording_enabled and provider != "chat"
        if disclosure_enabled:
            lead.consent_recorded = True
            lead.consent_at = datetime.now(UTC)

        chosen_lang = language or lead.preferred_language or "en-IN"
        stored_name = (
            lead.name.strip()
            if (not is_new and lead.name and lead.name.strip().lower() not in GREETING_WORDS)
            else None
        )
        session_id = uuid.uuid4().hex
        session = AgentSession(
            session_id=session_id,
            call_id=call.id,
            lead_id=lead.id,
            phone_e164=lead.phone_e164,
            language=chosen_lang,
            name=None,  # Never pre-populate verified caller name from phone match alone
            stored_profile_name=stored_name,
            identity_status="awaiting_confirm" if stored_name else "unverified",
            email=None,
        )
        greeting = greeting_text(
            settings.business_name,
            language=chosen_lang,
            stored_profile_name=stored_name,
            disclosure_enabled=disclosure_enabled,
        )
        session.history.append({"role": "assistant", "content": greeting})
        await append_transcript_turn(db, call.id, "agent", greeting, language=chosen_lang, latency_ms=0)
        db.add(
            AgentSessionRecord(
                session_id=session_id,
                call_id=call.id,
                lead_id=lead.id,
                state_json=self._serialize_session(session),
                version=1,
                expires_at=datetime.now(UTC) + SESSION_TTL,
            )
        )
        await db.commit()
        await db.refresh(lead)
        self._sessions[session_id] = session
        return session, greeting, lead

    async def handle_message(self, db: AsyncSession, session_id: str, user_text: str) -> AgentTurnResult:
        async with self._lock_for(session_id):
            return await self._handle_message_locked(db, session_id, user_text)

    async def _handle_message_locked(self, db: AsyncSession, session_id: str, user_text: str) -> AgentTurnResult:
        t0 = time.perf_counter()
        rec = await self._load_session_record(db, session_id)
        if not rec:
            raise KeyError("Session not found or expired")
        session = self._deserialize_session(rec.state_json)
        expected_version = rec.version
        if session.state == "ended":
            raise ValueError("Conversation has already ended. Please start a new session.")

        settings = get_settings()
        lead = (await db.execute(select(Lead).where(Lead.id == session.lead_id))).scalar_one()
        call = (await db.execute(select(Call).where(Call.id == session.call_id))).scalar_one()
        services = await load_active_services(db)

        text = user_text.strip()
        session.language = detect_language(text, session.language)
        lead.preferred_language = session.language
        call.language_detected = session.language
        session.history.append({"role": "user", "content": text})
        await append_transcript_turn(db, call.id, "caller", text, language=session.language)

        appointment_obj: Appointment | None = None
        reply: str = ""

        # 1. Always honor immediate human handover request
        if is_human_handover_request(text):
            reply = await self._trigger_handover(db, session, lead, call, reason="requested")
        elif session.state == "handed_over":
            reply = handover_text(session.language, reason="requested")
        # 2. Global termination / goodbye intent BEFORE field extraction & fallback
        elif self._is_termination_intent(text):
            reply = self._terminate_conversation(session, call, settings.business_name)
        elif session.state == "booked":
            reply = await self._handle_post_booking_turn(db, session, lead, call, settings.business_name, text)
        elif session.state == "await_new_booking_confirm":
            reply = self._handle_new_booking_confirm(session, text)
        else:
            # Handle identity questions honestly before field extraction so questions
            # like "Did I tell my name is Shiva?" are never misparsed as giving a name.
            if IDENTITY_QUESTION_RE.search(text):
                reply = self._answer_identity_question(session)
            else:
                # Extract deterministic fields first (works with or without LLM!)
                self._extract_fields(text, session, services, settings.business_timezone)

                # Handle identity confirmation for existing CRM profile
                if session.identity_status == "awaiting_confirm" and not session.caller_provided_name:
                    reply = await self._handle_identity_confirmation(db, session, lead, call, services, text)
                # Handle confirmation state strictly in code
                elif session.state == "await_readback_yes":
                    if is_clear_yes(text):
                        session.readback_confirmed = True
                        reply, appointment_obj = await self._execute_booking(db, session, lead, call)
                    elif is_clear_no(text):
                        session.readback_confirmed = False
                        session.selected_slot = None
                        session.state = "offer_slots" if session.offered_slots else "collect_info"
                        reply = self._localized_retry_after_no(session)
                    else:
                        reply = await self._handle_stuck_or_repeat_readback(db, session, lead, call)
                elif PRICE_RE.search(text):
                    reply = self._grounded_price_reply(services, session.language)
                elif HOURS_RE.search(text):
                    reply = self._grounded_hours_reply(session)
                elif SERVICES_RE.search(text):
                    reply = self._grounded_services_reply(services, session)
                elif CANCEL_RE.search(text):
                    reply = self._cancel_or_reschedule_reply(session.language)
                elif WHY_INFO_Q_RE.search(text):
                    reply = (
                        "We ask for your name, email, and service so we can book the right slot and send your confirmation details. "
                        f"{self._next_prompt_suffix(session)}"
                    )
                elif GREETING_ONLY_RE.match(text):
                    reply = self._greeting_follow_up(session)
                else:
                    # Try LLM tool-assisted turn when configured, else deterministic state machine
                    llm_reply = await self._try_llm_turn(db, session, lead, call, services, text)
                    if llm_reply is not None:
                        reply, appointment_obj = llm_reply
                    else:
                        reply, appointment_obj = await self._deterministic_turn(
                            db, session, lead, call, services, text
                        )

        # Persist only caller-provided/confirmed details; never overwrite an existing lead's
        # stored identity if the caller denied being the stored profile (e.g. family/shared phone).
        if not session.profile_denied:
            if session.caller_confirmed_name:
                lead.name = session.caller_confirmed_name
            elif session.caller_provided_name and not lead.name:
                lead.name = session.caller_provided_name
        if session.email:
            lead.email = session.email
        if session.requirement:
            lead.requirement = session.requirement
        if (
            session.name
            and session.requirement
            and not session.booking_succeeded
            and lead.stage in (LeadStage.new, LeadStage.contacted)
        ):
            await transition_lead_stage(
                db, lead, LeadStage.qualified, changed_by_type="agent", call_id=call.id,
                reason="Caller name and requirement collected",
            )

        call.stuck_count = session.stuck_count
        latency_ms = int((time.perf_counter() - t0) * 1000)
        session.history.append({"role": "assistant", "content": reply})
        await append_transcript_turn(
            db, call.id, "agent", reply, language=session.language, latency_ms=latency_ms
        )
        call.summary = self._build_summary(session, lead)
        upd = await db.execute(
            update(AgentSessionRecord)
            .where(
                AgentSessionRecord.session_id == session_id,
                AgentSessionRecord.version == expected_version,
            )
            .values(
                state_json=self._serialize_session(session),
                version=expected_version + 1,
                expires_at=datetime.now(UTC) + SESSION_TTL,
                updated_at=datetime.now(UTC),
            )
        )
        if upd.rowcount == 0:
            await db.rollback()
            raise RuntimeError("Concurrent session state conflict; please retry.")
        await db.commit()
        await db.refresh(lead)
        self._sessions[session_id] = session

        return AgentTurnResult(
            reply=reply,
            language=session.language,
            state=session.state,
            stuck_count=session.stuck_count,
            handover_triggered=session.handover_triggered,
            offered_slots=session.offered_slots,
            appointment=appointment_obj,
            lead_stage=lead.stage,
            latency_ms=latency_ms,
            call_id=session.call_id,
            lead_id=session.lead_id,
        )

    async def end_session(self, db: AsyncSession, session_id: str, duration_seconds: int | None = None) -> Call | None:
        async with self._lock_for(session_id):
            rec = await self._load_session_record(db, session_id)
            if not rec:
                return None
            session = self._deserialize_session(rec.state_json)
            session.state = "ended"
            call = (await db.execute(select(Call).where(Call.id == session.call_id))).scalar_one_or_none()
            if not call:
                return None
            if call.status == CallStatus.in_progress:
                call.status = CallStatus.transferred if session.handover_triggered else CallStatus.completed
            call.ended_at = datetime.now(UTC)
            if duration_seconds is not None:
                call.duration_seconds = duration_seconds
            else:
                started_utc = call.started_at if call.started_at.tzinfo else call.started_at.replace(tzinfo=UTC)
                call.duration_seconds = max(1, int((call.ended_at - started_utc).total_seconds()))
            call.estimated_cost_inr = estimate_call_cost_inr(call.duration_seconds)
            if not call.outcome:
                if session.appointment_id:
                    call.outcome = "booked"
                elif session.handover_triggered:
                    call.outcome = "handover"
                else:
                    call.outcome = "completed"
            rec.state_json = self._serialize_session(session)
            rec.version += 1
            await db.commit()
            await db.refresh(call)
            self._sessions[session_id] = session
            return call

    def _is_termination_intent(self, text: str) -> bool:
        if FALSE_TERMINATION_RE.search(text) or CANCEL_RE.search(text):
            return False
        return bool(GOODBYE_RE.match(text.strip()))

    def _terminate_conversation(self, session: AgentSession, call: Call, business_name: str) -> str:
        session.state = "ended"
        call.status = CallStatus.completed
        call.ended_at = call.ended_at or datetime.now(UTC)
        call.outcome = "booked" if session.appointment_id else "completed"
        name_part = f", {session.name}" if session.name else ""
        if session.language == "te-IN":
            return f"{business_name} ను సంప్రదించినందుకు ధన్యవాదాలు{name_part}. శుభ దినం. బై!"
        if session.language == "hi-IN":
            return f"{business_name} से संपर्क करने के लिए धन्यवाद{name_part}। आपका दिन शुभ हो। अलविदा!"
        if session.appointment_id:
            return f"Thank you for contacting {business_name}{name_part}. Your booking is confirmed. Have a wonderful day. Goodbye!"
        return f"Thank you for contacting {business_name}{name_part}. Have a wonderful day. Goodbye!"

    async def _handle_post_booking_turn(
        self,
        db: AsyncSession,
        session: AgentSession,
        lead: Lead,
        call: Call,
        business_name: str,
        text: str,
    ) -> str:
        slot_label = session.selected_slot[2] if session.selected_slot else "your selected time"
        name_part = f", {session.name}" if session.name else ""

        if NEW_BOOKING_RE.search(text):
            session.state = "await_new_booking_confirm"
            return "I can help with that. Would you like to start a new appointment booking?"

        if CANCEL_RE.search(text):
            return self._cancel_or_reschedule_reply(session.language)

        appt: Appointment | None = None
        if session.appointment_id:
            appt = (
                await db.execute(select(Appointment).where(Appointment.id == session.appointment_id))
            ).scalar_one_or_none()

        if EMAIL_RESEND_RE.search(text):
            if not appt:
                return "Your appointment is confirmed, but I cannot currently verify the email status. Our team can help check it."
            if appt.email_status.value == "sent":
                return (
                    "Your confirmation email was already sent to "
                    f"{appt.attendee_email}. Please also check your spam or promotions folder if you cannot find it."
                )
            outcome = await book_appointment_idempotent(
                db,
                lead=lead,
                starts_at=appt.starts_at,
                ends_at=appt.ends_at,
                attendee_email=appt.attendee_email,
                service_id=appt.service_id,
                resource_id=appt.resource_id,
                call_id=appt.call_id,
                idempotency_key=appt.idempotency_key,
                changed_by_type="agent",
                calendar=self._calendar_provider,
                email_provider=self._email_provider,
            )
            if outcome.email_ok:
                return (
                    "I've resent your confirmation email to "
                    f"{appt.attendee_email}. Please also check your spam or promotions folder if you cannot find it."
                )
            return (
                "I tried resending the confirmation email, but it still could not be sent right now. "
                "I've logged a follow-up for our team to email you manually."
            )

        if EMAIL_STATUS_Q_RE.search(text) or EXISTING_BOOKING_Q_RE.search(text):
            if not appt:
                return "Your appointment is confirmed, but I cannot currently verify the email status. Our team can help check it."
            es = appt.email_status.value
            if es == "sent":
                return (
                    f"Your appointment for {slot_label} is confirmed, and your confirmation email was successfully sent. "
                    "Please also check your spam or promotions folder if you cannot find it."
                )
            if es == "failed":
                return (
                    "Your appointment is confirmed, but the confirmation email could not be sent. "
                    "I can try sending it again or arrange for our team to follow up."
                )
            if es == "pending":
                return "Your appointment is confirmed. Your confirmation email is still being processed."
            return "Your appointment is confirmed, but I cannot currently verify the email status. Our team can help check it."

        if THANKS_RE.search(text):
            if session.language == "te-IN":
                return f"స్వాగతం{name_part}! {business_name} ను ఎంచుకున్నందుకు ధన్యవాదాలు."
            if session.language == "hi-IN":
                return f"आपका स्वागत है{name_part}! {business_name} को चुनने के लिए धन्यवाद। आपका दिन शुभ हो!"
            return f"You're welcome{name_part}! Thank you for choosing {business_name}. Have a wonderful day!"

        if ACK_RE.match(text):
            if session.language == "te-IN":
                return f"మీ అపాయింట్‌మెంట్ ({slot_label}) నిర్ధారించబడింది. ఇంకేమైనా సహాయం కావాలా?"
            if session.language == "hi-IN":
                return f"आपका अपॉइंटमेंट ({slot_label}) कन्फर्म हो गया है। क्या मैं आपकी और कोई मदद कर सकती हूँ?"
            return f"You're welcome! Your appointment for {slot_label} is confirmed. Is there anything else I can help you with?"

        return (
            f"Your appointment for {slot_label} is confirmed. "
            "Let me know if you have any questions about it, want to book another appointment, or say 'bye' to finish."
        )

    def _handle_new_booking_confirm(self, session: AgentSession, text: str) -> str:
        if is_clear_yes(text):
            session.state = "collect_info"
            session.requirement = None
            session.service_id = None
            session.preferred_date = None
            session.offered_slots = []
            session.selected_slot = None
            session.readback_confirmed = False
            session.booking_succeeded = False
            session.booking_attempt_id = uuid.uuid4().hex
            session.stuck_count = 0
            return "Great! What service or requirement would you like to book for your new appointment?"
        if GOODBYE_RE.search(text):
            session.state = "ended"
            return "Thank you for calling. Your existing booking remains confirmed. Goodbye!"
        session.state = "booked"
        return "Okay, I've kept your existing booking as is. Is there anything else I can help you with?"

    def _extract_fields(self, text: str, session: AgentSession, services: list[Service], tz_name: str) -> None:
        if m := EMAIL_RE.search(text):
            session.email = m.group(0).lower()
        if m := NAME_RE.search(text):
            raw_tokens = m.group(1).strip(" .,।").split()
            kept: list[str] = []
            for tok in raw_tokens:
                if tok.lower() in NAME_STOPWORDS:
                    break
                kept.append(tok)
            candidate = " ".join(kept)
            if candidate and len(candidate) >= 2 and candidate.lower() not in GREETING_WORDS:
                normalized_name = candidate.title() if candidate.isascii() else candidate
                session.caller_provided_name = normalized_name
                session.caller_confirmed_name = normalized_name
                session.name = normalized_name
                session.identity_status = "confirmed"
                session.just_gave_name = True
        req_date, _, _, _ = self._parse_date_time_query(text, tz_name)
        if req_date:
            session.preferred_date = req_date

        # Match against configured services only
        low = text.lower()
        for svc in services:
            if svc.code.lower() in low or svc.name.lower() in low or any(
                tok in low for tok in svc.name.lower().split() if len(tok) > 4
            ):
                session.requirement = svc.name
                session.service_id = svc.id
                break

        # Telugu / Hindi fallback keywords for generic consultation intent
        if not session.requirement and (
            any(k in low for k in ("book", "appointment", "consult", "visit", "slot", "cleaning", "filling"))
            or any(k in text for k in ("అపాయింట్", "కన్సల్టేషన్", "బుక్", "अपॉइंटमेंट", "बुकिंग", "परामर्श"))
        ):
            session.requirement = services[0].name if services else "General Consultation"
            session.service_id = services[0].id if services else None

    def _answer_identity_question(self, session: AgentSession) -> str:
        if session.caller_provided_name:
            if session.language == "te-IN":
                return f"అవును, ఈ సంభాషణలో మీరు మీ పేరు {session.caller_provided_name} అని చెప్పారు. {self._next_prompt_suffix(session)}"
            if session.language == "hi-IN":
                return f"जी हाँ, आपने इस बातचीत में अपना नाम {session.caller_provided_name} बताया है। {self._next_prompt_suffix(session)}"
            return f"Yes, you told me your name is {session.caller_provided_name} in this conversation. {self._next_prompt_suffix(session)}"

        session.identity_status = "denied"
        session.profile_denied = True
        session.stored_profile_name = None
        session.name = None
        if session.language == "te-IN":
            return "లేదు, ఈ సంభాషణలో మీరు మీ పేరు చెప్పలేదు. అలా ఊహించినందుకు క్షమించండి. మిమ్మల్ని ఏమని పిలవాలి?"
        if session.language == "hi-IN":
            return "नहीं, आपने इस बातचीत में अपना नाम नहीं बताया है। मान लेने के लिए माफ़ी चाहती हूँ। मैं आपको किस नाम से बुलाऊँ?"
        return "No, you haven't told me your name in this conversation. I apologize for assuming it. What should I call you?"

    async def _handle_identity_confirmation(
        self,
        db: AsyncSession,
        session: AgentSession,
        lead: Lead,
        call: Call,
        services: list[Service],
        text: str,
    ) -> str:
        if is_clear_yes(text):
            session.caller_provided_name = session.stored_profile_name
            session.caller_confirmed_name = session.stored_profile_name
            session.name = session.stored_profile_name
            session.identity_status = "confirmed"
            session.stuck_count = 0
            if session.language == "te-IN":
                return f"ధన్యవాదాలు {session.name}! మీకు ఏ సేవ లేదా అపాయింట్‌మెంట్ కావాలి?"
            if session.language == "hi-IN":
                return f"धन्यवाद {session.name}! आपको कौन-सी सेवा या अपॉइंटमेंट चाहिए?"
            return f"Thank you, {session.name}! What service or requirement can I help you book today?"

        if is_clear_no(text):
            session.identity_status = "denied"
            session.profile_denied = True
            session.stored_profile_name = None
            session.name = None
            session.stuck_count = 0
            if session.language == "te-IN":
                return "పొరపాటుకు క్షమించండి! దయచేసి మీ పేరు చెప్పగలరా?"
            if session.language == "hi-IN":
                return "ग़लतफ़हमी के लिए माफ़ी चाहती हूँ! कृपया अपना नाम बताएं?"
            return "I apologize for the mix-up! What should I call you?"

        # If caller ignored identity prompt and answered with a question or service/email,
        # keep stored_profile_name unverified and answer/progress naturally.
        if HOURS_RE.search(text):
            return self._grounded_hours_reply(session)
        if SERVICES_RE.search(text):
            return self._grounded_services_reply(services, session)
        if PRICE_RE.search(text):
            return self._grounded_price_reply(services, session.language)

        session.stuck_count += 1
        if session.stuck_count >= 2:
            return await self._trigger_handover(db, session, lead, call, reason="stuck")
        return f"I'm sorry, could you confirm whether you are {session.stored_profile_name}, or tell me your name?"

    def _grounded_hours_reply(self, session: AgentSession) -> str:
        hours = format_hours_summary()
        return f"Our business hours are: {hours}. {self._next_prompt_suffix(session)}"

    def _grounded_services_reply(self, services: list[Service], session: AgentSession) -> str:
        names = ", ".join(s.name for s in services[:5]) if services else "General Consultation"
        return f"We currently offer: {names}. {self._next_prompt_suffix(session)}"

    def _cancel_or_reschedule_reply(self, language: str) -> str:
        if language == "te-IN":
            return "అపాయింట్‌మెంట్ రద్దు లేదా మార్పు కోసం నేను మిమ్మల్ని మా టీమ్‌కు కలుపుతాను లేదా కొత్త స్లాట్ బుక్ చేయగలను. ఏజెంట్‌తో మాట్లాడాలా?"
        if language == "hi-IN":
            return "अपॉइंटमेंट रद्द या बदलने के लिए मैं आपको हमारी टीम से जोड़ सकती हूँ या नया स्लॉट बुक कर सकती हूँ। क्या आप एजेंट से बात करना चाहेंगे?"
        return "To cancel or reschedule an existing appointment, I can connect you to our team or help you book a new slot. Would you like me to transfer you to an agent?"

    def _greeting_follow_up(self, session: AgentSession) -> str:
        if session.identity_status == "awaiting_confirm" and session.stored_profile_name:
            return f"Hello! I found an existing customer profile with the name {session.stored_profile_name}. Are you {session.stored_profile_name}?"
        return f"Hello! {self._next_prompt_suffix(session)}"

    def _next_prompt_suffix(self, session: AgentSession) -> str:
        if not session.name:
            return self._ask_missing_field(session, "name")
        if not session.requirement:
            return self._ask_missing_field(session, "requirement")
        if not session.email:
            return self._ask_missing_field(session, "email")
        return "Would you like me to check available appointment slots?"

    def _grounded_price_reply(self, services: list[Service], language: str) -> str:
        priced = [s for s in services if s.price_inr is not None]
        if priced:
            items = ", ".join(f"{s.name}: ₹{float(s.price_inr):.0f}" for s in priced[:4])
            if language == "te-IN":
                return f"మా సేవల ధరలు: {items}. మీరు అపాయింట్‌మెంట్ బుక్ చేయాలనుకుంటున్నారా?"
            if language == "hi-IN":
                return f"हमारी सेवाओं की कीमत: {items}। क्या आप अपॉइंटमेंट बुक करना चाहेंगे?"
            return f"Our listed prices are: {items}. Would you like to book a slot?"
        if language == "te-IN":
            return "ఖచ్చితమైన ధరను మా టీమ్ మీ అవసరాన్ని బట్టి నిర్ధారిస్తుంది — నేను ధర ఊహించి చెప్పను. నేను మీకు కన్సల్టేషన్ స్లాట్ బుక్ చేయమంటారా?"
        if language == "hi-IN":
            return "सटीक कीमत हमारी टीम आपकी ज़रूरत देखकर कन्फर्म करेगी — मैं अंदाज़ा नहीं लगा सकती। क्या मैं आपके लिए एक स्लॉट बुक कर दूँ?"
        return "Our team will confirm the exact pricing based on your requirement — I can't quote unverified prices. Would you like to book a consultation slot?"

    def _parse_date_time_query(
        self, text: str, tz_name: str
    ) -> tuple[date | None, tuple[int, int] | None, str | None, bool]:
        """Parse natural date, time, part-of-day, or earlier-slot requests in business timezone."""
        low = text.lower()
        today_local = datetime.now(UTC).astimezone(get_business_tz()).date()
        req_date: date | None = None

        if m := DATE_ISO_RE.search(text):
            try:
                req_date = date.fromisoformat(m.group(1))
            except ValueError:
                req_date = None
        elif "tomorrow" in low or "రేపు" in text or "कल" in text:
            req_date = today_local + timedelta(days=1)
        elif "today" in low or "ఈరోజు" in text or "आज" in text:
            req_date = today_local
        else:
            for name, wd in WEEKDAY_MAP.items():
                if re.search(rf"\b{name}\b", low):
                    delta = (wd - today_local.weekday()) % 7
                    req_date = today_local + timedelta(days=delta)
                    break

        req_time: tuple[int, int] | None = None
        if tm := TIME_QUERY_RE.search(low):
            h_str = tm.group(1) or tm.group(4) or tm.group(7)
            m_str = tm.group(2) or tm.group(5) or "0"
            ampm = (tm.group(3) or tm.group(6) or tm.group(8) or "").lower()
            hour = int(h_str)
            minute = int(m_str)
            if 0 <= hour <= 23 and 0 <= minute < 60:
                if ampm == "pm" and hour < 12:
                    hour += 12
                elif ampm == "am" and hour == 12:
                    hour = 0
                elif not ampm and 1 <= hour <= 7:
                    hour += 12
                req_time = (hour, minute)

        part_of_day = pm.group(1).lower() if (pm := PART_OF_DAY_RE.search(low)) else None
        wants_earlier = bool(EARLIER_RE.search(low))
        return req_date, req_time, part_of_day, wants_earlier

    async def _handle_date_time_query(
        self,
        db: AsyncSession,
        session: AgentSession,
        lead: Lead,
        call: Call,
        services: list[Service],
        req_date: date | None,
        req_time: tuple[int, int] | None,
        part_of_day: str | None,
        wants_earlier: bool,
    ) -> str:
        """Check real calendar availability for natural date/time requests without losing customer info."""
        tz = get_business_tz()
        target_date = req_date or session.preferred_date
        duration = None
        if session.service_id:
            svc = next((s for s in services if s.id == session.service_id), None)
            if svc:
                duration = svc.duration_minutes

        try:
            slots = await find_available_slots(
                db,
                preferred_date=target_date,
                duration_minutes=duration,
                limit=12,
                calendar=self._calendar_provider,
            )
            if target_date:
                day_slots = [s for s in slots if s[0].astimezone(tz).date() == target_date]
            else:
                day_slots = slots
            fallback_slots = slots[:3] if slots else await find_available_slots(
                db, preferred_date=None, duration_minutes=duration, limit=3, calendar=self._calendar_provider
            )
        except CalendarError as exc:
            logger.warning("Calendar check failed during date/time query: %s", exc)
            await create_follow_up(
                db,
                reason="calendar_failed",
                lead_id=lead.id,
                call_id=call.id,
                notes=f"Live availability check failed: {exc}",
            )
            return self._calendar_unavailable_reply(session.language)

        if req_date:
            session.preferred_date = req_date

        # 1. Exact time check (e.g. "Is Saturday at 10:30 available?" / "Why not Saturday at 10:30?" / "11 AM")
        if req_time is not None:
            pool = day_slots if target_date else slots
            matched = [
                s for s in pool
                if (s[0].astimezone(tz).hour, s[0].astimezone(tz).minute) == req_time
            ]
            if matched:
                others = [s for s in (day_slots or fallback_slots) if s != matched[0]][:2]
                session.offered_slots = [matched[0], *others]
                session.state = "offer_slots"
                session.stuck_count = 0
                options = " ".join(f"{i+1}) {lbl}." for i, (_, _, lbl) in enumerate(session.offered_slots))
                return f"Yes, {matched[0][2]} is available! Reply 1 to select it, or pick another option: {options}"

            alternatives = (day_slots or fallback_slots)[:3]
            if not alternatives:
                return self._no_slots_reply(session.language)
            session.offered_slots = alternatives
            session.state = "offer_slots"
            session.stuck_count = 0
            req_t_str = f"{req_time[0]:02d}:{req_time[1]:02d}"
            day_str = target_date.strftime("%a %d %b") if target_date else "that day"
            options = " ".join(f"{i+1}) {lbl}." for i, (_, _, lbl) in enumerate(alternatives))
            return (
                f"Sorry, {day_str} at {req_t_str} IST is not available (it is either already booked or outside available hours). "
                f"Here are the nearest available slots: {options} Please say 1, 2, or 3."
            )

        # 2. Part-of-day check (morning / afternoon / evening)
        if part_of_day:
            pool = day_slots if target_date else slots
            if part_of_day == "morning":
                filtered = [s for s in pool if s[0].astimezone(tz).hour < 12]
            elif part_of_day == "afternoon":
                filtered = [s for s in pool if 12 <= s[0].astimezone(tz).hour < 17]
            else:
                filtered = [s for s in pool if s[0].astimezone(tz).hour >= 17]
            chosen = filtered[:3]
            if chosen:
                session.offered_slots = chosen
                session.state = "offer_slots"
                session.stuck_count = 0
                options = " ".join(f"{i+1}) {lbl}." for i, (_, _, lbl) in enumerate(chosen))
                return f"Here are our available {part_of_day} slots: {options} Please say 1, 2, or 3."
            alternatives = (day_slots or fallback_slots)[:3]
            if not alternatives:
                return self._no_slots_reply(session.language)
            session.offered_slots = alternatives
            session.state = "offer_slots"
            session.stuck_count = 0
            options = " ".join(f"{i+1}) {lbl}." for i, (_, _, lbl) in enumerate(alternatives))
            return f"We don't have any {part_of_day} openings for that day, but these slots are available: {options} Please say 1, 2, or 3."

        # 3. Earlier slot or specific date query
        chosen = (day_slots or fallback_slots)[:3]
        if not chosen:
            return self._no_slots_reply(session.language)
        session.offered_slots = chosen
        session.state = "offer_slots"
        session.stuck_count = 0
        options = " ".join(f"{i+1}) {lbl}." for i, (_, _, lbl) in enumerate(chosen))
        if target_date and not day_slots:
            return f"We don't have openings on {target_date.strftime('%a %d %b')}. Here are our earliest available slots: {options} Please say 1, 2, or 3."
        if wants_earlier:
            return f"Here are our earliest available slots: {options} Please say 1, 2, or 3."
        return f"Here are the available slots: {options} Please say 1, 2, or 3."

    async def _deterministic_turn(
        self,
        db: AsyncSession,
        session: AgentSession,
        lead: Lead,
        call: Call,
        services: list[Service],
        text: str,
    ) -> tuple[str, Appointment | None]:
        # If offering slots, check date/time availability questions first, then slot selection
        if session.state == "offer_slots" and session.offered_slots:
            req_date, req_time, part_of_day, wants_earlier = self._parse_date_time_query(
                text, get_settings().business_timezone
            )
            if req_date or req_time or part_of_day or wants_earlier:
                return await self._handle_date_time_query(
                    db, session, lead, call, services, req_date, req_time, part_of_day, wants_earlier
                ), None

            m = SLOT_CHOICE_RE.search(text)
            if m:
                idx = WORD_TO_IDX.get(m.group(1).lower())
                if idx and 1 <= idx <= len(session.offered_slots):
                    session.selected_slot = session.offered_slots[idx - 1]
                    if not session.email:
                        return self._ask_missing_field(session, "email"), None
                    if not session.name:
                        return self._ask_missing_field(session, "name"), None
                    session.state = "await_readback_yes"
                    session.stuck_count = 0
                    return (
                        readback_text(session.selected_slot[2], session.email, session.name, session.language),
                        None,
                    )
            return await self._increment_stuck(db, session, lead, call), None

        # Collect missing fields step by step
        missing = []
        if not session.name:
            missing.append("name")
        if not session.requirement:
            missing.append("requirement")
        if not session.email:
            missing.append("email")

        # Count stuck if user sent something that added no useful info
        if missing and len(text.split()) <= 1 and not EMAIL_RE.search(text) and not session.preferred_date:
            # Handle plain short answer when asking specifically for name (ignore greetings/questions)
            clean_tok = text.strip(" .,!?")
            if (
                missing == ["name"] or (missing[0] == "name" and clean_tok.replace(" ", "").isalpha())
            ) and clean_tok.lower() not in GREETING_WORDS and "?" not in text:
                normalized_name = clean_tok.title() if clean_tok.isascii() else clean_tok
                session.caller_provided_name = normalized_name
                session.caller_confirmed_name = normalized_name
                session.name = normalized_name
                session.identity_status = "confirmed"
                session.just_gave_name = True
                missing.pop(0)
            else:
                return await self._increment_stuck(db, session, lead, call), None

        if missing:
            prefix = (
                f"Nice to meet you, {session.name}! "
                if (session.just_gave_name and session.name and session.language == "en-IN" and missing[0] == "requirement")
                else ""
            )
            session.just_gave_name = False
            return f"{prefix}{self._ask_missing_field(session, missing[0])}", None

        # All fields collected -> fetch REAL calendar slots and offer 2-3
        duration = None
        if session.service_id:
            svc = next((s for s in services if s.id == session.service_id), None)
            if svc:
                duration = svc.duration_minutes
        try:
            slots = await find_available_slots(
                db,
                preferred_date=session.preferred_date,
                duration_minutes=duration,
                limit=3,
                calendar=self._calendar_provider,
            )
        except CalendarError as exc:
            logger.warning("Calendar check failed during agent turn: %s", exc)
            await create_follow_up(
                db,
                reason="calendar_failed",
                lead_id=lead.id,
                call_id=call.id,
                notes=f"Live availability check failed: {exc}",
            )
            return self._calendar_unavailable_reply(session.language), None

        if not slots:
            return self._no_slots_reply(session.language), None

        session.offered_slots = slots
        session.state = "offer_slots"
        session.stuck_count = 0
        opts = "; ".join(f"{i+1}) {lbl}" for i, (_, _, lbl) in enumerate(slots))
        if session.language == "te-IN":
            return f"ధన్యవాదాలు {session.name}! ఈ స్లాట్లు ఖాళీగా ఉన్నాయి: {opts}. మీకు ఏది కావాలి? (1, 2, లేదా 3 చెప్పండి)", None
        if session.language == "hi-IN":
            return f"धन्यवाद {session.name}! ये स्लॉट खाली हैं: {opts}। आप कौन-सा चुनना चाहेंगे? (1, 2, या 3 बताएं)", None
        return f"Thanks {session.name}! Here are the next available slots: {opts}. Which one works best for you (1, 2, or 3)?", None

    async def _try_llm_turn(
        self,
        db: AsyncSession,
        session: AgentSession,
        lead: Lead,
        call: Call,
        services: list[Service],
        text: str,
    ) -> tuple[str, Appointment | None] | None:
        client, model = get_llm_client_and_model()
        if not client or not model:
            return None
        try:
            sys_prompt = build_system_prompt(
                services_text=services_ground_truth_text(services),
                hours_text=format_hours_summary(),
                language=session.language,
            )
            state_note = (
                f"\nCURRENT SESSION STATE: state={session.state}, name={session.name}, "
                f"email={session.email}, requirement={session.requirement}, "
                f"offered_slots={[lbl for _, _, lbl in session.offered_slots]}, "
                f"selected_slot={session.selected_slot[2] if session.selected_slot else None}, "
                f"stuck_count={session.stuck_count}"
            )
            messages: list[dict] = [{"role": "system", "content": sys_prompt + state_note}]
            messages.extend(session.history[-10:])

            resp = await client.chat.completions.create(
                model=model,
                messages=messages,
                tools=AGENT_TOOLS,
                tool_choice="auto",
                temperature=0.2,
                max_tokens=220,
            )
            choice = resp.choices[0].message
            appointment_obj: Appointment | None = None

            if choice.tool_calls:
                tool_messages = []
                for tc in choice.tool_calls:
                    args = json.loads(tc.function.arguments or "{}")
                    if tc.function.name == "update_lead_info":
                        if args.get("name"):
                            session.name = str(args["name"]).strip()
                        if args.get("email") and EMAIL_RE.search(str(args["email"])):
                            session.email = str(args["email"]).strip().lower()
                        if args.get("requirement"):
                            session.requirement = str(args["requirement"]).strip()
                        if args.get("preferred_language") in ("en-IN", "te-IN", "hi-IN"):
                            session.language = args["preferred_language"]
                        result_str = "Saved caller info."
                    elif tc.function.name == "check_availability":
                        pref = None
                        if args.get("preferred_date"):
                            try:
                                pref = date.fromisoformat(args["preferred_date"])
                            except ValueError:
                                pref = None
                        slots = await find_available_slots(
                            db, preferred_date=pref, limit=3, calendar=self._calendar_provider
                        )
                        session.offered_slots = slots
                        session.state = "offer_slots" if slots else session.state
                        result_str = json.dumps([{"index": i + 1, "label": lbl} for i, (_, _, lbl) in enumerate(slots)])
                    elif tc.function.name == "request_readback":
                        idx = int(args.get("slot_index", 1))
                        if 1 <= idx <= len(session.offered_slots) and session.email and session.name:
                            session.selected_slot = session.offered_slots[idx - 1]
                            session.state = "await_readback_yes"
                            result_str = readback_text(
                                session.selected_slot[2], session.email, session.name, session.language
                            )
                            return result_str, None
                        result_str = "Missing slot, name, or email before readback."
                    elif tc.function.name == "confirm_booking":
                        if session.state == "await_readback_yes" and session.readback_confirmed and args.get("caller_said_yes"):
                            reply_txt, appointment_obj = await self._execute_booking(db, session, lead, call)
                            return reply_txt, appointment_obj
                        result_str = "BLOCKED: Caller has NOT confirmed readback yet. Perform readback and wait for yes."
                    elif tc.function.name == "transfer_to_human":
                        return await self._trigger_handover(db, session, lead, call, reason="requested"), None
                    else:
                        result_str = "Unknown tool."
                    tool_messages.append({"role": "tool", "tool_call_id": tc.id, "content": result_str})

                follow = await client.chat.completions.create(
                    model=model,
                    messages=messages + [choice.model_dump(exclude_none=True)] + tool_messages,
                    temperature=0.2,
                    max_tokens=180,
                )
                return (follow.choices[0].message.content or "").strip(), appointment_obj

            if choice.content:
                return choice.content.strip(), None
        except Exception as exc:
            logger.warning("LLM turn failed, falling back to deterministic engine: %s", exc)
        return None

    async def _execute_booking(
        self, db: AsyncSession, session: AgentSession, lead: Lead, call: Call
    ) -> tuple[str, Appointment | None]:
        if not session.selected_slot or not session.email or not session.readback_confirmed:
            return "I need to read back your date, time, and email and hear a 'yes' before booking.", None
        start_utc, end_utc, label = session.selected_slot
        try:
            outcome = await book_appointment_idempotent(
                db,
                lead=lead,
                starts_at=start_utc,
                ends_at=end_utc,
                attendee_email=session.email,
                service_id=session.service_id,
                call_id=call.id,
                booking_attempt_id=session.booking_attempt_id,
                confirmed_by_caller=True,
                changed_by_type="agent",
                calendar=self._calendar_provider,
                email_provider=self._email_provider,
            )
            session.state = "booked"
            session.booking_succeeded = True
            session.offered_slots = []
            session.appointment_id = outcome.appointment.id
            call.outcome = "booked" if outcome.calendar_ok else "booked_with_sync_error"
            return outcome.user_message, outcome.appointment
        except SlotConflictError:
            session.state = "offer_slots"
            session.selected_slot = None
            session.readback_confirmed = False
            session.offered_slots = await find_available_slots(
                db, preferred_date=session.preferred_date, limit=3, calendar=self._calendar_provider
            )
            return f"Sorry, {label} was just taken. Please pick another available slot.", None

    async def _trigger_handover(
        self, db: AsyncSession, session: AgentSession, lead: Lead, call: Call, *, reason: str
    ) -> str:
        settings = get_settings()
        session.state = "handed_over"
        session.handover_triggered = True
        call.status = CallStatus.transferred
        call.outcome = f"handover_{reason}"
        call.transferred_to = settings.human_handover_phone
        await create_follow_up(
            db,
            reason=f"handover_{reason}",
            lead_id=lead.id,
            call_id=call.id,
            notes=f"Call handed over to {settings.human_handover_phone} (reason={reason}, stuck={session.stuck_count})",
            due_in_minutes=15,
        )
        return handover_text(session.language, reason=reason)

    async def _increment_stuck(
        self, db: AsyncSession, session: AgentSession, lead: Lead, call: Call
    ) -> str:
        session.stuck_count += 1
        if session.stuck_count >= 2:
            return await self._trigger_handover(db, session, lead, call, reason="stuck")
        if session.language == "te-IN":
            return "క్షమించండి, నాకు సరిగ్గా అర్థం కాలేదు. దయచేసి మీ పేరు, సేవ మరియు ఈమెయిల్ మళ్లీ చెప్పగలరా?"
        if session.language == "hi-IN":
            return "माफ़ कीजिए, मैं ठीक से समझ नहीं पाई। कृपया अपना नाम, सेवा और ईमेल दोबारा बताएं।"
        return "Sorry, I didn't catch that clearly. Could you repeat your name, requirement, and email?"

    async def _handle_stuck_or_repeat_readback(
        self, db: AsyncSession, session: AgentSession, lead: Lead, call: Call
    ) -> str:
        session.stuck_count += 1
        if session.stuck_count >= 2:
            return await self._trigger_handover(db, session, lead, call, reason="stuck")
        assert session.selected_slot is not None and session.email and session.name
        return readback_text(session.selected_slot[2], session.email, session.name, session.language)

    def _ask_missing_field(self, session: AgentSession, field_name: str) -> str:
        if session.language == "te-IN":
            return {
                "name": "దయచేసి మీ పూర్తి పేరు చెప్పగలరా?",
                "requirement": "మీకు ఏ సేవ లేదా అపాయింట్‌మెంట్ కావాలి?",
                "email": "నిర్ధారణ కోసం మీ ఈమెయిల్ చిరునామా చెప్పగలరా?",
            }[field_name]
        if session.language == "hi-IN":
            return {
                "name": "कृपया अपना पूरा नाम बताएं?",
                "requirement": "आपको कौन-सी सेवा या अपॉइंटमेंट चाहिए?",
                "email": "कन्फर्मेशन भेजने के लिए कृपया अपना ईमेल पता बताएं।",
            }[field_name]
        return {
            "name": "May I have your full name, please?",
            "requirement": "What service or requirement can I help you book today?",
            "email": "What email address should I send the confirmation to?",
        }[field_name]

    def _localized_retry_after_no(self, session: AgentSession) -> str:
        if session.language == "te-IN":
            return "సరే, నేను బుక్ చేయలేదు. మీకు వేరే స్లాట్ లేదా వేరే ఈమెయిల్ కావాలంటే చెప్పండి."
        if session.language == "hi-IN":
            return "ठीक है, मैंने बुक नहीं किया। आप कोई दूसरा स्लॉट या ईमेल बताना चाहें तो बताएं।"
        return "Okay, I did not book it. Would you like to pick a different slot or update your email?"

    def _calendar_unavailable_reply(self, language: str) -> str:
        if language == "te-IN":
            return "ప్రస్తుతం లైవ్ క్యాలెండర్ అందుబాటులో లేదు. నేను మీ వివరాలు నమోదు చేశాను, మా టీమ్ త్వరలో కాల్ చేసి నిర్ధారిస్తుంది."
        if language == "hi-IN":
            return "अभी लाइव कैलेंडर उपलब्ध नहीं है। मैंने आपकी जानकारी सेव कर ली है, हमारी टीम जल्द ही कॉल करके कन्फर्म करेगी।"
        return "I can't check our live calendar right now. I've logged your details and our team will call you shortly to confirm a slot."

    def _no_slots_reply(self, language: str) -> str:
        if language == "te-IN":
            return "ఆ తేదీలో ఖాళీ స్లాట్లు లేవు. దయచేసి వేరే రోజు చెప్పగలరా?"
        if language == "hi-IN":
            return "उस तारीख को कोई स्लॉट खाली नहीं है। कृपया कोई और दिन बताएं?"
        return "No slots are available for that date. Could you try another day?"

    def _build_summary(self, session: AgentSession, lead: Lead) -> str:
        parts = [
            f"Lang={session.language}",
            f"Name={session.name or lead.name or 'Unknown'}",
            f"Req={session.requirement or 'Pending'}",
            f"Email={session.email or 'Pending'}",
            f"State={session.state}",
        ]
        if session.selected_slot:
            parts.append(f"Slot={session.selected_slot[2]}")
        return " | ".join(parts)


agent_engine = AgentEngine()
