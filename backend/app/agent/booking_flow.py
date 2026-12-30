"""Slot availability querying and idempotent booking execution helpers."""
from __future__ import annotations

import logging
from datetime import date

from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.replies import calendar_unavailable_reply, no_slots_reply
from app.db.models import Appointment, Call, Lead, Service
from app.services.booking_service import (
    SlotConflictError,
    book_appointment_idempotent,
    find_available_slots,
)
from app.services.business_config import get_business_tz
from app.services.calendar_service import CalendarError
from app.services.crm_service import create_follow_up

logger = logging.getLogger(__name__)


async def handle_date_time_query_flow(
    db: AsyncSession,
    session,
    lead: Lead,
    call: Call,
    services: list[Service],
    req_date: date | None,
    req_time: tuple[int, int] | None,
    part_of_day: str | None,
    wants_earlier: bool,
    calendar_provider=None,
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
            calendar=calendar_provider,
        )
        if target_date:
            day_slots = [s for s in slots if s[0].astimezone(tz).date() == target_date]
        else:
            day_slots = slots
        fallback_slots = (
            slots[:3]
            if slots
            else await find_available_slots(
                db, preferred_date=None, duration_minutes=duration, limit=3, calendar=calendar_provider
            )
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
        return calendar_unavailable_reply(session.language)

    if req_date:
        session.preferred_date = req_date

    if req_time is not None:
        pool = day_slots if target_date else slots
        matched = [
            s for s in pool if (s[0].astimezone(tz).hour, s[0].astimezone(tz).minute) == req_time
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
            return no_slots_reply(session.language)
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
            return no_slots_reply(session.language)
        session.offered_slots = alternatives
        session.state = "offer_slots"
        session.stuck_count = 0
        options = " ".join(f"{i+1}) {lbl}." for i, (_, _, lbl) in enumerate(alternatives))
        return f"We don't have any {part_of_day} openings for that day, but these slots are available: {options} Please say 1, 2, or 3."

    chosen = (day_slots or fallback_slots)[:3]
    if not chosen:
        return no_slots_reply(session.language)
    session.offered_slots = chosen
    session.state = "offer_slots"
    session.stuck_count = 0
    options = " ".join(f"{i+1}) {lbl}." for i, (_, _, lbl) in enumerate(chosen))
    if target_date and not day_slots:
        return f"We don't have openings on {target_date.strftime('%a %d %b')}. Here are our earliest available slots: {options} Please say 1, 2, or 3."
    if wants_earlier:
        return f"Here are our earliest available slots: {options} Please say 1, 2, or 3."
    return f"Here are the available slots: {options} Please say 1, 2, or 3."


async def execute_booking_flow(
    db: AsyncSession,
    session,
    lead: Lead,
    call: Call,
    *,
    calendar_provider=None,
    email_provider=None,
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
            calendar=calendar_provider,
            email_provider=email_provider,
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
            db, preferred_date=session.preferred_date, limit=3, calendar=calendar_provider
        )
        return f"Sorry, {label} was just taken. Please pick another available slot.", None
