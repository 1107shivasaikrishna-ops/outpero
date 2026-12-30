from __future__ import annotations

import uuid
from datetime import UTC, date, datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import check_public_rate_limit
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
    validate_public_slot,
)
from app.services.calendar_service import CalendarError
from app.services.crm_service import create_follow_up, get_or_create_lead_by_phone

router = APIRouter(prefix="/api/public", tags=["public-booking"])


@router.get("/services", response_model=list[ServiceOut])
async def public_list_services(db: AsyncSession = Depends(get_db)) -> list[ServiceOut]:
    res = await db.execute(select(Service).where(Service.is_active.is_(True)).order_by(Service.name))
    return [ServiceOut.model_validate(s) for s in res.scalars().all()]


@router.get("/availability", response_model=list[SlotOption])
async def public_availability(
    request: Request,
    preferred_date: date | None = None,
    service_id: uuid.UUID | None = None,
    limit: int = Query(default=12, ge=1, le=24),
    db: AsyncSession = Depends(get_db),
) -> list[SlotOption]:
    """Return ONLY open slots — never exposes other customers' booking details."""
    client_ip = request.client.host if request.client else "unknown"
    check_public_rate_limit(f"avail:{client_ip}", max_attempts=30, window_seconds=60)
    duration = None
    if service_id:
        res = await db.execute(select(Service).where(Service.id == service_id, Service.is_active.is_(True)))
        svc = res.scalar_one_or_none()
        if not svc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Service not found or inactive")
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
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> PublicBookingResponse:
    """Website booking endpoint using the exact same central booking service & Postgres locks."""
    client_ip = request.client.host if request.client else "unknown"
    check_public_rate_limit(f"book:{client_ip}", max_attempts=10, window_seconds=60)
    if not payload.consent_confirmed:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Customer consent is required before booking an appointment.",
        )
    try:
        await validate_public_slot(db, starts_at=payload.starts_at, service_id=payload.service_id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    try:
        lead, is_new = await get_or_create_lead_by_phone(
            db,
            payload.phone,
            source="website_booking",
            preferred_language=payload.preferred_language,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    submitted_name = payload.name.strip()
    submitted_email = str(payload.email).strip().lower()
    if is_new or not lead.name:
        lead.name = submitted_name
    if is_new or not lead.email:
        lead.email = submitted_email

    if not is_new and (
        (lead.name and lead.name.strip() != submitted_name)
        or (lead.email and lead.email.strip().lower() != submitted_email)
    ):
        await create_follow_up(
            db,
            reason="public_booking_detail_mismatch",
            lead_id=lead.id,
            notes=f"Public booking submitted name='{submitted_name}', email='{submitted_email}' (existing lead kept unchanged).",
        )

    if payload.consent_confirmed and not lead.consent_recorded:
        lead.consent_recorded = True
        lead.consent_at = datetime.now(UTC)

    try:
        outcome = await book_appointment_idempotent(
            db,
            lead=lead,
            starts_at=payload.starts_at,
            ends_at=None,
            attendee_email=submitted_email,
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
