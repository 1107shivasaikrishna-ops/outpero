from __future__ import annotations

import uuid
from datetime import UTC, date, datetime

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Service
from app.db.session import get_db
from app.schemas.crm import (
    PublicBookingRequest,
    PublicBookingResponse,
    ServiceOut,
    SlotOption,
)
from app.services.booking_service import (
    SlotConflictError,
    book_appointment_idempotent,
    find_available_slots,
)
from app.services.calendar_service import CalendarError
from app.services.crm_service import get_or_create_lead_by_phone

router = APIRouter(prefix="/api/public", tags=["public-booking"])


@router.get("/services", response_model=list[ServiceOut])
async def public_list_services(db: AsyncSession = Depends(get_db)) -> list[ServiceOut]:
    res = await db.execute(select(Service).where(Service.is_active.is_(True)).order_by(Service.name))
    return [ServiceOut.model_validate(s) for s in res.scalars().all()]


@router.get("/availability", response_model=list[SlotOption])
async def public_availability(
    preferred_date: date | None = None,
    service_id: uuid.UUID | None = None,
    limit: int = Query(default=12, ge=1, le=24),
    db: AsyncSession = Depends(get_db),
) -> list[SlotOption]:
    """Return ONLY open slots — never exposes other customers' booking details."""
    duration = None
    if service_id:
        res = await db.execute(select(Service).where(Service.id == service_id, Service.is_active.is_(True)))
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


@router.post("/book", response_model=PublicBookingResponse, status_code=status.HTTP_201_CREATED)
async def public_book_appointment(
    payload: PublicBookingRequest,
    db: AsyncSession = Depends(get_db),
) -> PublicBookingResponse:
    """Website booking endpoint using the exact same central booking service & Postgres locks."""
    try:
        lead, _ = await get_or_create_lead_by_phone(
            db,
            payload.phone,
            source="website_booking",
            preferred_language=payload.preferred_language,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    lead.name = payload.name.strip()
    lead.email = str(payload.email).strip().lower()
    if payload.consent_confirmed and not lead.consent_recorded:
        lead.consent_recorded = True
        lead.consent_at = datetime.now(UTC)

    try:
        outcome = await book_appointment_idempotent(
            db,
            lead=lead,
            starts_at=payload.starts_at,
            ends_at=payload.ends_at,
            attendee_email=str(payload.email),
            service_id=payload.service_id,
            booking_attempt_id=payload.booking_attempt_id,
            confirmed_by_caller=True,
            changed_by_type="system",
        )
    except SlotConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    return PublicBookingResponse(
        appointment_id=outcome.appointment.id,
        starts_at=outcome.appointment.starts_at,
        ends_at=outcome.appointment.ends_at,
        status=outcome.appointment.status,
        email_status=outcome.appointment.email_status,
        message=outcome.user_message,
    )
