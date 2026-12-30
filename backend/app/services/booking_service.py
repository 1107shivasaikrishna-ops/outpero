from __future__ import annotations

import hashlib
import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.models import (
    Appointment,
    AppointmentStatus,
    EmailStatus,
    Lead,
    LeadStage,
    Service,
)
from app.services.business_config import (
    format_slot_local,
    generate_candidate_slots,
    get_business_tz,
)
from app.services.calendar_service import (
    CalendarError,
    CalendarProvider,
    get_calendar_provider,
)
from app.services.crm_service import create_follow_up, transition_lead_stage
from app.services.email_service import (
    EmailProvider,
    EmailSendError,
    get_email_provider,
    render_confirmation_email,
)

logger = logging.getLogger(__name__)


class SlotConflictError(RuntimeError):
    """Raised when the requested slot overlaps an existing active booking."""


@dataclass
class BookingOutcome:
    appointment: Appointment
    already_existed: bool
    calendar_ok: bool
    email_ok: bool
    user_message: str


def make_idempotency_key(
    *,
    lead_id: uuid.UUID,
    starts_at: datetime,
    attendee_email: str,
    call_id: uuid.UUID | None = None,
    service_id: uuid.UUID | None = None,
    resource_id: str = "default",
    booking_attempt_id: str | None = None,
) -> str:
    if booking_attempt_id and booking_attempt_id.strip():
        return hashlib.sha256(f"attempt:{lead_id}:{booking_attempt_id.strip()}".encode()).hexdigest()[:48]
    base = (
        f"{lead_id}:{call_id or 'direct'}:{service_id or 'any'}:{resource_id}:"
        f"{starts_at.astimezone(UTC).isoformat()}:{attendee_email.lower().strip()}"
    )
    return hashlib.sha256(base.encode("utf-8")).hexdigest()[:48]


async def find_available_slots(
    db: AsyncSession,
    *,
    preferred_date: date | None = None,
    duration_minutes: int | None = None,
    limit: int = 3,
    resource_id: str = "default",
    days_ahead: int | None = None,
    calendar: CalendarProvider | None = None,
) -> list[tuple[datetime, datetime, str]]:
    """Return up to `limit` truly open (start_utc, end_utc, label_local) slots."""
    settings = get_settings()
    candidates = generate_candidate_slots(
        start_date=preferred_date,
        duration_minutes=duration_minutes,
        days_ahead=days_ahead or (2 if preferred_date else settings.booking_window_days),
        settings=settings,
    )
    if not candidates:
        return []

    range_start = candidates[0][0]
    range_end = candidates[-1][1]

    # 1. Busy slots from PostgreSQL CRM database
    res = await db.execute(
        select(Appointment.starts_at, Appointment.ends_at).where(
            Appointment.resource_id == resource_id,
            Appointment.status.in_(
                [AppointmentStatus.pending, AppointmentStatus.confirmed, AppointmentStatus.calendar_failed]
            ),
            Appointment.starts_at < range_end,
            Appointment.ends_at > range_start,
        )
    )
    busy: list[tuple[datetime, datetime]] = []
    for s_dt, e_dt in res.all():
        s_u = s_dt if s_dt.tzinfo else s_dt.replace(tzinfo=UTC)
        e_u = e_dt if e_dt.tzinfo else e_dt.replace(tzinfo=UTC)
        busy.append((s_u, e_u))

    # 2. Busy slots from Google Calendar (fail gracefully if unavailable)
    cal = calendar or get_calendar_provider(settings)
    try:
        ext_busy = await cal.get_busy_intervals(range_start, range_end)
        for s_dt, e_dt in ext_busy:
            s_u = s_dt if s_dt.tzinfo else s_dt.replace(tzinfo=UTC)
            e_u = e_dt if e_dt.tzinfo else e_dt.replace(tzinfo=UTC)
            busy.append((s_u, e_u))
    except CalendarError as exc:
        logger.warning("External calendar freebusy check failed; returning DB-only check: %s", exc)
        raise

    tz = get_business_tz(settings)
    open_slots: list[tuple[datetime, datetime, str]] = []
    for c_start, c_end in candidates:
        if preferred_date and c_start.astimezone(tz).date() < preferred_date:
            continue
        if any(c_start < b_end and c_end > b_start for b_start, b_end in busy):
            continue
        open_slots.append((c_start, c_end, format_slot_local(c_start, settings)))
        if len(open_slots) >= limit:
            break
    return open_slots


def _is_overlapping(
    a_start: datetime, a_end: datetime, b_start: datetime, b_end: datetime
) -> bool:
    au = a_start if a_start.tzinfo else a_start.replace(tzinfo=UTC)
    ae = a_end if a_end.tzinfo else a_end.replace(tzinfo=UTC)
    bu = b_start if b_start.tzinfo else b_start.replace(tzinfo=UTC)
    be = b_end if b_end.tzinfo else b_end.replace(tzinfo=UTC)
    return au < be and ae > bu


async def validate_public_slot(
    db: AsyncSession,
    *,
    starts_at: datetime,
    service_id: uuid.UUID | None = None,
) -> Service | None:
    """Ensure starts_at is on the real open slot grid for an active service."""
    settings = get_settings()
    service_obj: Service | None = None
    if service_id is not None:
        svc_res = await db.execute(
            select(Service).where(Service.id == service_id, Service.is_active.is_(True))
        )
        service_obj = svc_res.scalar_one_or_none()
        if not service_obj:
            raise ValueError("Unknown or inactive service.")

    start_utc = starts_at.astimezone(UTC) if starts_at.tzinfo else starts_at.replace(tzinfo=UTC)
    tz = get_business_tz(settings)
    now_local = datetime.now(UTC).astimezone(tz)
    start_local = start_utc.astimezone(tz)
    max_day = now_local.date() + timedelta(days=settings.booking_window_days)
    if start_local.date() < now_local.date() or start_local.date() > max_day:
        raise ValueError("Requested date is outside the allowed booking window.")

    duration_min = service_obj.duration_minutes if service_obj else settings.default_slot_minutes
    candidates = generate_candidate_slots(
        start_date=start_local.date(),
        duration_minutes=duration_min,
        days_ahead=0,
        settings=settings,
    )
    if not any(s == start_utc for s, _ in candidates):
        raise ValueError("Requested time is not an open bookable slot for this service.")
    return service_obj


async def book_appointment_idempotent(
    db: AsyncSession,
    *,
    lead: Lead,
    starts_at: datetime,
    ends_at: datetime | None = None,
    attendee_email: str,
    service_id: uuid.UUID | None = None,
    resource_id: str = "default",
    call_id: uuid.UUID | None = None,
    idempotency_key: str | None = None,
    booking_attempt_id: str | None = None,
    confirmed_by_caller: bool = False,
    changed_by_type: str = "agent",
    changed_by_id: uuid.UUID | None = None,
    calendar: CalendarProvider | None = None,
    email_provider: EmailProvider | None = None,
) -> BookingOutcome:
    """
    Create an appointment safely:
    1. Idempotency key returns the existing booking without duplicate events or emails.
    2. Prevents double-bookings (DB overlap check + Postgres btree_gist EXCLUDE constraint + freebusy).
    3. Creates Google Calendar event & sends email; logs honest failures and creates follow-up tasks.
    """
    settings = get_settings()
    start_utc = starts_at.astimezone(UTC) if starts_at.tzinfo else starts_at.replace(tzinfo=UTC)

    service_obj: Service | None = None
    if service_id:
        svc_res = await db.execute(select(Service).where(Service.id == service_id))
        service_obj = svc_res.scalar_one_or_none()
        if not service_obj:
            raise ValueError("Unknown service.")
    duration_min = service_obj.duration_minutes if service_obj else settings.default_slot_minutes
    end_utc = (
        (ends_at.astimezone(UTC) if ends_at.tzinfo else ends_at.replace(tzinfo=UTC))
        if ends_at
        else start_utc + timedelta(minutes=duration_min)
    )
    if end_utc <= start_utc:
        raise ValueError("Appointment end time must be after start time")
    if (end_utc - start_utc) > timedelta(minutes=480):
        raise ValueError("Appointment duration cannot exceed 480 minutes")

    idem_key = (idempotency_key or make_idempotency_key(
        lead_id=lead.id,
        starts_at=start_utc,
        attendee_email=attendee_email,
        call_id=call_id,
        service_id=service_obj.id if service_obj else service_id,
        resource_id=resource_id,
        booking_attempt_id=booking_attempt_id,
    )).strip()

    # 1. Check idempotency key FIRST (retries never duplicate!)
    existing_res = await db.execute(
        select(Appointment).where(Appointment.idempotency_key == idem_key)
    )
    existing = existing_res.scalar_one_or_none()
    if existing:
        if (
            existing.status == AppointmentStatus.cancelled
            and idempotency_key is None
            and booking_attempt_id is None
        ):
            idem_key = f"{idem_key[:39]}-{uuid.uuid4().hex[:8]}"
        else:
            return await _finish_side_effects_for_existing(
                db, existing, lead, service_obj, calendar, email_provider
            )

    if start_utc <= datetime.now(UTC):
        raise ValueError("Appointment start time must be in the future")

    # 2. Check DB overlap inside current transaction (defense-in-depth + SQLite test parity)
    overlap_q = select(Appointment).where(
        Appointment.resource_id == resource_id,
        Appointment.status.in_(
            [AppointmentStatus.pending, AppointmentStatus.confirmed, AppointmentStatus.calendar_failed]
        ),
        Appointment.starts_at < end_utc,
        Appointment.ends_at > start_utc,
    )
    try:
        dialect_name = db.get_bind().dialect.name
    except Exception:
        dialect_name = ""
    if dialect_name == "postgresql":
        overlap_q = overlap_q.with_for_update()
    conflict_res = await db.execute(overlap_q)
    if conflict_res.scalars().first():
        raise SlotConflictError("That time slot is already booked. Please choose another slot.")

    # 3. Check Google Calendar freebusy right before reserving
    cal = calendar or get_calendar_provider(settings)
    cal_check_error: str | None = None
    try:
        ext_busy = await cal.get_busy_intervals(start_utc, end_utc)
        if any(_is_overlapping(start_utc, end_utc, bs, be) for bs, be in ext_busy):
            raise SlotConflictError("That time slot is already busy on the calendar. Please pick another slot.")
    except CalendarError as exc:
        cal_check_error = str(exc)
        logger.warning("Calendar freebusy failed during booking; proceeding with DB hold: %s", exc)

    # 4. Reserve row in DB (PostgreSQL EXCLUDE USING gist enforces atomicity under concurrency)
    appointment = Appointment(
        lead_id=lead.id,
        call_id=call_id,
        service_id=service_obj.id if service_obj else None,
        resource_id=resource_id,
        starts_at=start_utc,
        ends_at=end_utc,
        attendee_email=attendee_email.strip().lower(),
        status=AppointmentStatus.pending,
        idempotency_key=idem_key,
        email_status=EmailStatus.pending,
        confirmed_by_caller_at=datetime.now(UTC) if confirmed_by_caller else None,
    )
    db.add(appointment)
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        # Race condition: check if same idempotency_key won, else it's a double-booking conflict!
        retry_res = await db.execute(
            select(Appointment).where(Appointment.idempotency_key == idem_key)
        )
        winner = retry_res.scalar_one_or_none()
        if winner:
            return BookingOutcome(
                appointment=winner,
                already_existed=True,
                calendar_ok=winner.status == AppointmentStatus.confirmed,
                email_ok=winner.email_status == EmailStatus.sent,
                user_message="Your booking is already recorded.",
            )
        raise SlotConflictError("That time slot was just taken by another caller.") from exc

    # Commit the slot hold immediately so concurrent callers see it before external API calls
    await db.commit()
    await db.refresh(appointment)

    return await _run_external_sync(
        db,
        appointment=appointment,
        lead=lead,
        service_obj=service_obj,
        calendar=cal,
        email_provider=email_provider or get_email_provider(settings),
        cal_preflight_error=cal_check_error,
        already_existed=False,
        changed_by_type=changed_by_type,
        changed_by_id=changed_by_id,
    )


async def _finish_side_effects_for_existing(
    db: AsyncSession,
    appointment: Appointment,
    lead: Lead,
    service_obj: Service | None,
    calendar: CalendarProvider | None,
    email_provider: EmailProvider | None,
) -> BookingOutcome:
    settings = get_settings()
    if appointment.status == AppointmentStatus.cancelled:
        return BookingOutcome(
            appointment=appointment,
            already_existed=True,
            calendar_ok=False,
            email_ok=False,
            user_message="This appointment was cancelled and cannot be revived.",
        )
    if appointment.status == AppointmentStatus.confirmed and appointment.email_status == EmailStatus.sent:
        return BookingOutcome(
            appointment=appointment,
            already_existed=True,
            calendar_ok=True,
            email_ok=True,
            user_message=(
                f"Your appointment for {format_slot_local(appointment.starts_at, settings)} "
                "is already confirmed and the email was already sent."
            ),
        )
    return await _run_external_sync(
        db,
        appointment=appointment,
        lead=lead,
        service_obj=service_obj,
        calendar=calendar or get_calendar_provider(settings),
        email_provider=email_provider or get_email_provider(settings),
        cal_preflight_error=None,
        already_existed=True,
        changed_by_type="system",
        changed_by_id=None,
    )


async def _run_external_sync(
    db: AsyncSession,
    *,
    appointment: Appointment,
    lead: Lead,
    service_obj: Service | None,
    calendar: CalendarProvider,
    email_provider: EmailProvider,
    cal_preflight_error: str | None,
    already_existed: bool,
    changed_by_type: str,
    changed_by_id: uuid.UUID | None,
) -> BookingOutcome:
    settings = get_settings()
    service_name = service_obj.name if service_obj else (lead.requirement or "Consultation")
    slot_label = format_slot_local(appointment.starts_at, settings)

    # 1. Google Calendar event (skip if already created)
    calendar_ok = appointment.status == AppointmentStatus.confirmed and bool(appointment.google_event_id)
    calendar_link: str | None = None
    if not calendar_ok:
        if cal_preflight_error:
            appointment.status = AppointmentStatus.calendar_failed
            appointment.calendar_error = cal_preflight_error
            await create_follow_up(
                db,
                reason="calendar_failed",
                lead_id=lead.id,
                call_id=appointment.call_id,
                appointment_id=appointment.id,
                notes=f"Calendar check failed for {slot_label}: {cal_preflight_error}",
                due_in_minutes=30,
            )
        else:
            try:
                cal_res = await calendar.create_event(
                    booking_id=str(appointment.id),
                    summary=f"{service_name} — {lead.name or lead.phone_e164}",
                    description=(
                        f"Booked by AI Caller App\n"
                        f"Caller: {lead.name or 'Unknown'} ({lead.phone_e164})\n"
                        f"Email: {appointment.attendee_email}\n"
                        f"Requirement: {lead.requirement or service_name}\n"
                        f"Appointment ID: {appointment.id}"
                    ),
                    starts_at=appointment.starts_at,
                    ends_at=appointment.ends_at,
                    attendee_email=appointment.attendee_email,
                    timezone_name=settings.business_timezone,
                )
                appointment.google_calendar_id = cal_res.calendar_id
                appointment.google_event_id = cal_res.event_id
                appointment.status = AppointmentStatus.confirmed
                appointment.calendar_error = None
                calendar_link = cal_res.html_link
                calendar_ok = True
            except CalendarError as exc:
                appointment.status = AppointmentStatus.calendar_failed
                appointment.calendar_error = str(exc)
                await create_follow_up(
                    db,
                    reason="calendar_failed",
                    lead_id=lead.id,
                    call_id=appointment.call_id,
                    appointment_id=appointment.id,
                    notes=f"Google Calendar event failed for {slot_label}: {exc}",
                    due_in_minutes=30,
                )

    # 2. Confirmation email (skip if already sent)
    email_ok = appointment.email_status == EmailStatus.sent
    if not email_ok:
        subject, text_body, html_body = render_confirmation_email(
            business_name=settings.business_name,
            customer_name=lead.name or "",
            service_name=service_name,
            slot_label=slot_label,
            language=lead.preferred_language,
            calendar_link=calendar_link,
        )
        try:
            mail_res = await email_provider.send(
                to_email=appointment.attendee_email,
                subject=subject,
                text_body=text_body,
                html_body=html_body,
                idempotency_key=f"appt-confirm-{appointment.id}",
            )
            appointment.email_status = EmailStatus.sent
            appointment.email_provider_id = mail_res.provider_message_id
            appointment.email_error = None
            email_ok = True
        except EmailSendError as exc:
            appointment.email_status = EmailStatus.failed
            appointment.email_error = str(exc)
            await create_follow_up(
                db,
                reason="email_failed",
                lead_id=lead.id,
                call_id=appointment.call_id,
                appointment_id=appointment.id,
                notes=f"Confirmation email failed for {appointment.attendee_email}: {exc}",
                due_in_minutes=30,
            )

    # 3. Advance CRM lead stage to booked
    if lead.stage in (LeadStage.new, LeadStage.contacted, LeadStage.qualified):
        await transition_lead_stage(
            db,
            lead,
            LeadStage.booked,
            changed_by_type=changed_by_type,
            changed_by_id=changed_by_id,
            call_id=appointment.call_id,
            reason=f"Appointment reserved for {slot_label}",
        )

    await db.commit()
    await db.refresh(appointment)

    # 4. Honest status message back to caller/agent
    if calendar_ok and email_ok:
        msg = f"Booked! Your appointment is confirmed for {slot_label} and a confirmation email has been sent to {appointment.attendee_email}."
    elif calendar_ok and not email_ok:
        msg = (
            f"Your appointment for {slot_label} is confirmed on our calendar, "
            f"but I couldn't send the confirmation email to {appointment.attendee_email} right now. "
            "I've logged it for our team to email you shortly."
        )
    elif not calendar_ok and email_ok:
        msg = (
            f"I've temporarily reserved {slot_label} and sent you an email, "
            "but our live calendar sync had a technical issue. Our team will confirm your slot shortly."
        )
    else:
        msg = (
            f"I've held {slot_label} in our system, but both the calendar sync and confirmation email "
            "hit a technical error. I've flagged this for our team to confirm with you right away."
        )

    return BookingOutcome(
        appointment=appointment,
        already_existed=already_existed,
        calendar_ok=calendar_ok,
        email_ok=email_ok,
        user_message=msg,
    )
