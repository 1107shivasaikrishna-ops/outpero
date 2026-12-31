from __future__ import annotations

import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import get_settings
from app.core.security import get_current_user, normalize_phone_e164
from app.db.models import Call, CallStatus, Lead, User
from app.db.session import get_db
from app.schemas.crm import (
    CallCreate,
    CallDetailOut,
    CallOut,
    CallUpdate,
    OutboundCallRequest,
    TranscriptCreate,
    TranscriptOut,
)
from app.services.crm_service import (
    append_transcript_turn,
    estimate_call_cost_inr,
    get_or_create_lead_by_phone,
)
from app.services.telephony_service import TelephonyError, get_telephony_provider

router = APIRouter(prefix="/api/calls", tags=["calls"])


@router.get("", response_model=list[CallOut])
async def list_calls(
    call_status: CallStatus | None = Query(default=None, alias="status"),
    missed_or_failed: bool = False,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    _user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[CallOut]:
    query = select(Call).order_by(Call.started_at.desc()).limit(limit).offset(offset)
    if missed_or_failed:
        query = query.where(Call.status.in_([CallStatus.missed, CallStatus.failed]))
    elif call_status:
        query = query.where(Call.status == call_status)
    res = await db.execute(query)
    return [CallOut.model_validate(c) for c in res.scalars().all()]


@router.post("", response_model=CallOut, status_code=status.HTTP_201_CREATED)
async def create_call(
    payload: CallCreate,
    _user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> CallOut:
    try:
        from_e164 = normalize_phone_e164(payload.from_phone)
        to_e164 = normalize_phone_e164(payload.to_phone)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    if payload.provider_call_uuid:
        existing = await db.execute(
            select(Call).where(Call.provider_call_uuid == payload.provider_call_uuid)
        )
        found = existing.scalar_one_or_none()
        if found:
            return CallOut.model_validate(found)

    lead, _ = await get_or_create_lead_by_phone(db, from_e164, source="inbound_call")
    call = Call(
        lead_id=lead.id,
        provider=payload.provider,
        provider_call_uuid=payload.provider_call_uuid,
        direction=payload.direction,
        from_phone=from_e164,
        to_phone=to_e164,
    )
    db.add(call)
    await db.commit()
    await db.refresh(call)
    return CallOut.model_validate(call)


@router.post("/outbound", response_model=CallOut, status_code=status.HTTP_201_CREATED)
async def initiate_outbound_call(
    payload: OutboundCallRequest,
    _user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> CallOut:
    """Initiate an authorized outbound AI call to a consented lead or E.164 phone number."""
    settings = get_settings()
    lead: Lead | None = None
    if payload.lead_id:
        res = await db.execute(select(Lead).where(Lead.id == payload.lead_id))
        lead = res.scalar_one_or_none()
        if not lead:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lead not found")
        if lead.erased_at is not None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Lead data was erased (DPDP)")
        to_e164 = lead.phone_e164
    elif payload.phone:
        try:
            to_e164 = normalize_phone_e164(payload.phone)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        lead, _ = await get_or_create_lead_by_phone(
            db, to_e164, source="outbound_call", preferred_language=payload.preferred_language
        )
    else:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Provide lead_id or phone")

    if not lead.consent_recorded and not payload.consent_confirmed:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Customer consent is required before placing an outbound call.",
        )
    if payload.consent_confirmed and not lead.consent_recorded:
        lead.consent_recorded = True
        lead.consent_at = datetime.now(UTC)

    # Prevent duplicate concurrent outbound/active calls to the same customer
    active_res = await db.execute(
        select(Call).where(
            Call.lead_id == lead.id,
            Call.status == CallStatus.in_progress,
        )
    )
    if active_res.scalar_one_or_none():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An active call is already in progress for this lead.",
        )

    call_id = uuid.uuid4()
    if settings.telephony_provider == "superfone":
        from_e164 = settings.superfone_from_number or settings.plivo_from_number or "+918000000000"
        base = settings.public_base_url.rstrip("/")
        token_qs = f"&token={settings.superfone_webhook_secret}" if settings.superfone_webhook_secret else ""
        answer_url = f"{base}/webhooks/superfone/outbound-answer?call_id={call_id}{token_qs}"
        hangup_url = f"{base}/webhooks/superfone/hangup?call_id={call_id}{token_qs}"
    else:
        from_e164 = settings.plivo_from_number or "+918000000000"
        base = settings.public_base_url.rstrip("/")
        answer_url = f"{base}/webhooks/plivo/outbound-answer?call_id={call_id}"
        hangup_url = f"{base}/webhooks/plivo/hangup?call_id={call_id}"

    telephony = get_telephony_provider(settings)
    try:
        out_res = await telephony.initiate_outbound_call(
            to_phone=to_e164,
            from_phone=from_e164,
            answer_url=answer_url,
            hangup_url=hangup_url,
        )
    except TelephonyError as exc:
        code = (
            status.HTTP_503_SERVICE_UNAVAILABLE
            if "disabled in production" in str(exc).lower()
            else status.HTTP_502_BAD_GATEWAY
        )
        raise HTTPException(status_code=code, detail=str(exc)) from exc

    call = Call(
        id=call_id,
        lead_id=lead.id,
        provider=out_res.provider,
        provider_call_uuid=out_res.provider_call_uuid,
        direction="outbound",
        from_phone=from_e164,
        to_phone=to_e164,
        status=CallStatus.in_progress,
        language_detected=lead.preferred_language,
        summary=payload.reason,
    )
    db.add(call)
    await db.commit()
    await db.refresh(call)
    return CallOut.model_validate(call)


@router.get("/{call_id}", response_model=CallDetailOut)
async def get_call_detail(
    call_id: uuid.UUID,
    _user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> CallDetailOut:
    res = await db.execute(
        select(Call)
        .options(selectinload(Call.transcripts), selectinload(Call.lead))
        .where(Call.id == call_id)
    )
    call = res.scalar_one_or_none()
    if not call:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Call not found")
    return CallDetailOut.model_validate(call)


@router.patch("/{call_id}", response_model=CallOut)
async def update_call(
    call_id: uuid.UUID,
    payload: CallUpdate,
    _user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> CallOut:
    res = await db.execute(select(Call).where(Call.id == call_id))
    call = res.scalar_one_or_none()
    if not call:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Call not found")
    data = payload.model_dump(exclude_unset=True)
    for k, v in data.items():
        setattr(call, k, v)
    if payload.status in (CallStatus.completed, CallStatus.missed, CallStatus.failed, CallStatus.transferred):
        if call.ended_at is None:
            call.ended_at = datetime.now(UTC)
        if call.estimated_cost_inr is None and call.duration_seconds:
            call.estimated_cost_inr = estimate_call_cost_inr(call.duration_seconds)
    await db.commit()
    await db.refresh(call)
    return CallOut.model_validate(call)


@router.post("/{call_id}/transcripts", response_model=TranscriptOut, status_code=status.HTTP_201_CREATED)
async def add_transcript(
    call_id: uuid.UUID,
    payload: TranscriptCreate,
    _user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> TranscriptOut:
    res = await db.execute(select(Call).where(Call.id == call_id))
    if not res.scalar_one_or_none():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Call not found")
    entry = await append_transcript_turn(
        db,
        call_id,
        payload.speaker,
        payload.text,
        language=payload.language,
        latency_ms=payload.latency_ms,
    )
    await db.commit()
    await db.refresh(entry)
    return TranscriptOut.model_validate(entry)
