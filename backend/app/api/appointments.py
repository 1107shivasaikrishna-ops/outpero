from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import get_settings
from app.core.security import get_current_user
from app.db.models import Appointment, AppointmentStatus, Lead, Service, User
from app.db.session import get_db
from app.schemas.crm import (
    AppointmentCreate,
    AppointmentOut,
    AppointmentReschedule,
    SlotOption,
)
from app.services.booking_service import (
    SlotConflictError,
    book_appointment_idempotent,
    find_available_slots,
)
from app.services.calendar_service import CalendarError, get_calendar_provider
from app.services.crm_service import create_follow_up

router = APIRouter(prefix="/api/appointments", tags=["appointments"])


def _to_out(appt: Appointment) -> AppointmentOut:
    out = AppointmentOut.model_validate(appt)
    out.lead_name = appt.lead.name if appt.lead else None
    out.lead_phone = appt.lead.phone_e164 if appt.lead else None
    out.service_name = appt.service.name if appt.service else None
    return out


@router.get("/calendar-status")
async def get_calendar_status(_user: User = Depends(get_current_user)) -> dict[str, object]:
    """Return non-secret Google Calendar & timezone configuration status."""
    s = get_settings()
    configured = s.google_calendar_provider == "google" and bool(
        s.google_service_account_json
        or s.google_service_account_file
        or (s.google_client_id and s.google_client_secret and s.google_refresh_token)
    )
    return {
        "provider": s.google_calendar_provider,
        "calendar_id": s.google_calendar_id,
        "timezone": s.business_timezone,
        "configured": configured if s.google_calendar_provider == "google" else True,
        "email_provider": s.email_provider,
    }


@router.get("", response_model=list[AppointmentOut])
async def list_appointments(
    upcoming_only: bool = False,
    appt_status: AppointmentStatus | None = Query(default=None, alias="status"),
    service_id: uuid.UUID | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    q: str | None = None,
    limit: int = Query(default=200, ge=1, le=500),
    _user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[AppointmentOut]:
    query = (
        select(Appointment)
        .options(selectinload(Appointment.lead), selectinload(Appointment.service))
        .order_by(Appointment.starts_at.asc())
        .limit(limit)
    )
    if upcoming_only:
        query = query.where(
            Appointment.starts_at >= datetime.now(UTC),
            Appointment.status.in_(
                [AppointmentStatus.pending, AppointmentStatus.confirmed, AppointmentStatus.calendar_failed]
            ),
        )
    if appt_status:
        query = query.where(Appointment.status == appt_status)
    if service_id:
        query = query.where(Appointment.service_id == service_id)
    if date_from:
        query = query.where(Appointment.starts_at >= date_from)
    if date_to:
        query = query.where(Appointment.starts_at <= date_to)
    if q and q.strip():
        like = f"%{q.strip()}%"
        query = query.join(Lead, Appointment.lead_id == Lead.id).where(
            or_(Lead.name.ilike(like), Lead.phone_e164.ilike(like), Appointment.attendee_email.ilike(like))
        )
    res = await db.execute(query)
    return [_to_out(a) for a in res.scalars().all()]


@router.get("/availability", response_model=list[SlotOption])
async def get_availability(
    preferred_date: date | None = None,
    service_id: uuid.UUID | None = None,
    limit: int = Query(default=3, ge=1, le=24),
    _user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[SlotOption]:
    duration = None
    if service_id:
        res = await db.execute(select(Service).where(Service.id == service_id))
        svc = res.scalar_one_or_none()
        if svc:
            duration = svc.duration_minutes
    try:
        slots = await find_available_slots(
            db, preferred_date=preferred_date, duration_minutes=duration, limit=limit
        )
    except CalendarError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Unable to check live calendar right now: {exc}",
        ) from exc
    return [SlotOption(starts_at=s, ends_at=e, label_local=lbl) for s, e, lbl in slots]


@router.post("", response_model=AppointmentOut, status_code=status.HTTP_201_CREATED)
async def create_appointment(
    payload: AppointmentCreate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> AppointmentOut:
    lead_res = await db.execute(select(Lead).where(Lead.id == payload.lead_id))
    lead = lead_res.scalar_one_or_none()
    if not lead:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lead not found")

    try:
        outcome = await book_appointment_idempotent(
            db,
            lead=lead,
            starts_at=payload.starts_at,
            ends_at=payload.ends_at,
            attendee_email=str(payload.attendee_email),
            service_id=payload.service_id,
            resource_id=payload.resource_id,
            call_id=payload.call_id,
            idempotency_key=payload.idempotency_key,
            confirmed_by_caller=payload.confirmed_by_caller,
            changed_by_type="user",
            changed_by_id=user.id,
        )
    except SlotConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    loaded = (
        await db.execute(
            select(Appointment)
            .options(selectinload(Appointment.lead), selectinload(Appointment.service))
            .where(Appointment.id == outcome.appointment.id)
        )
    ).scalar_one()
    return _to_out(loaded)


@router.post("/{appointment_id}/reschedule", response_model=AppointmentOut)
async def reschedule_appointment(
    appointment_id: uuid.UUID,
    payload: AppointmentReschedule,
    _user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> AppointmentOut:
    res = await db.execute(
        select(Appointment)
        .options(selectinload(Appointment.lead), selectinload(Appointment.service))
        .where(Appointment.id == appointment_id)
    )
    appt = res.scalar_one_or_none()
    if not appt:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Appointment not found")
    if appt.status == AppointmentStatus.cancelled:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Cannot reschedule a cancelled appointment")

    start_utc = (
        payload.starts_at.astimezone(UTC)
        if payload.starts_at.tzinfo
        else payload.starts_at.replace(tzinfo=UTC)
    )
    duration = appt.ends_at - appt.starts_at
    end_utc = (
        (
            payload.ends_at.astimezone(UTC)
            if payload.ends_at.tzinfo
            else payload.ends_at.replace(tzinfo=UTC)
        )
        if payload.ends_at
        else start_utc + (duration if duration > timedelta(0) else timedelta(minutes=30))
    )
    if start_utc <= datetime.now(UTC):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Start time must be in the future")
    if end_utc <= start_utc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="End time must be after start time")
    if (end_utc - start_utc) > timedelta(minutes=480):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Duration cannot exceed 480 minutes")

    conflict_res = await db.execute(
        select(Appointment).where(
            Appointment.id != appt.id,
            Appointment.resource_id == appt.resource_id,
            Appointment.status.in_(
                [AppointmentStatus.pending, AppointmentStatus.confirmed, AppointmentStatus.calendar_failed]
            ),
            Appointment.starts_at < end_utc,
            Appointment.ends_at > start_utc,
        )
    )
    if conflict_res.scalars().first():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="That new time slot overlaps an existing booking.",
        )

    settings = get_settings()
    cal = get_calendar_provider(settings)
    old_start = appt.starts_at.astimezone(UTC) if appt.starts_at.tzinfo else appt.starts_at.replace(tzinfo=UTC)
    old_end = appt.ends_at.astimezone(UTC) if appt.ends_at.tzinfo else appt.ends_at.replace(tzinfo=UTC)

    try:
        ext_busy = await cal.get_busy_intervals(start_utc, end_utc)
        for bs, be in ext_busy:
            bs_u = bs.astimezone(UTC) if bs.tzinfo else bs.replace(tzinfo=UTC)
            be_u = be.astimezone(UTC) if be.tzinfo else be.replace(tzinfo=UTC)
            if bs_u == old_start and be_u == old_end:
                continue
            if bs_u < end_utc and be_u > start_utc:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="That new time slot is busy on the external calendar.",
                )
    except HTTPException:
        raise
    except CalendarError as exc:
        await create_follow_up(
            db,
            reason="calendar_freebusy_failed",
            lead_id=appt.lead_id,
            appointment_id=appt.id,
            notes=f"External calendar conflict check failed during reschedule: {exc}",
        )

    appt.starts_at = start_utc
    appt.ends_at = end_utc
    if appt.google_event_id:
        try:
            await cal.update_event(
                event_id=appt.google_event_id,
                starts_at=start_utc,
                ends_at=end_utc,
                timezone_name=settings.business_timezone,
            )
            appt.status = AppointmentStatus.confirmed
            appt.calendar_error = None
        except CalendarError as exc:
            appt.status = AppointmentStatus.calendar_failed
            appt.calendar_error = str(exc)
            await create_follow_up(
                db,
                reason="calendar_reschedule_failed",
                lead_id=appt.lead_id,
                appointment_id=appt.id,
                notes=f"Reschedule calendar update failed: {exc}",
            )
    else:
        appt.calendar_error = None

    await db.commit()
    await db.refresh(appt)
    return _to_out(appt)


@router.post("/{appointment_id}/cancel", response_model=AppointmentOut)
async def cancel_appointment(
    appointment_id: uuid.UUID,
    _user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> AppointmentOut:
    res = await db.execute(
        select(Appointment)
        .options(selectinload(Appointment.lead), selectinload(Appointment.service))
        .where(Appointment.id == appointment_id)
    )
    appt = res.scalar_one_or_none()
    if not appt:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Appointment not found")
    if appt.status == AppointmentStatus.cancelled and not appt.google_event_id:
        return _to_out(appt)

    appt.status = AppointmentStatus.cancelled
    if appt.google_event_id:
        cal = get_calendar_provider(get_settings())
        try:
            await cal.delete_event(event_id=appt.google_event_id)
            appt.google_event_id = None
            appt.calendar_error = None
        except CalendarError as exc:
            appt.calendar_error = str(exc)
            await create_follow_up(
                db,
                reason="calendar_cancel_failed",
                lead_id=appt.lead_id,
                appointment_id=appt.id,
                notes=f"Calendar event deletion failed on cancel: {exc}",
            )

    await db.commit()
    await db.refresh(appt)
    return _to_out(appt)


@router.post("/{appointment_id}/retry-sync", response_model=AppointmentOut)
async def retry_appointment_sync(
    appointment_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> AppointmentOut:
    """Safely retry failed calendar event or confirmation email without duplicating either."""
    res = await db.execute(select(Appointment).where(Appointment.id == appointment_id))
    appt = res.scalar_one_or_none()
    if not appt:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Appointment not found")
    if appt.status == AppointmentStatus.cancelled:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot retry sync on a cancelled appointment",
        )
    lead_res = await db.execute(select(Lead).where(Lead.id == appt.lead_id))
    lead = lead_res.scalar_one()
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
        changed_by_type="user",
        changed_by_id=user.id,
    )
    loaded = (
        await db.execute(
            select(Appointment)
            .options(selectinload(Appointment.lead), selectinload(Appointment.service))
            .where(Appointment.id == outcome.appointment.id)
        )
    ).scalar_one()
    return _to_out(loaded)
