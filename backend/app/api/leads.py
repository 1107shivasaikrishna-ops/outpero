from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.security import get_current_user, normalize_phone_e164, require_admin
from app.db.models import Lead, LeadStage, StageHistory, User
from app.db.session import get_db
from app.schemas.crm import (
    LeadCreate,
    LeadDetailOut,
    LeadOut,
    LeadStageChange,
    LeadUpdate,
)
from app.services.crm_service import (
    erase_lead_pii,
    get_or_create_lead_by_phone,
    transition_lead_stage,
)

router = APIRouter(prefix="/api/leads", tags=["leads"])


@router.get("", response_model=list[LeadOut])
async def list_leads(
    stage: LeadStage | None = None,
    q: str | None = Query(default=None, description="Search by phone, name, or email"),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    _user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[LeadOut]:
    query = select(Lead).order_by(Lead.updated_at.desc()).limit(limit).offset(offset)
    if stage:
        query = query.where(Lead.stage == stage)
    if q:
        like = f"%{q.strip()}%"
        query = query.where(
            or_(Lead.phone_e164.ilike(like), Lead.name.ilike(like), Lead.email.ilike(like))
        )
    res = await db.execute(query)
    return [LeadOut.model_validate(item) for item in res.scalars().all()]


@router.get("/lookup", response_model=LeadOut | None)
async def lookup_by_phone(
    phone: str = Query(...),
    _user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> LeadOut | None:
    try:
        normalized = normalize_phone_e164(phone)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    res = await db.execute(select(Lead).where(Lead.phone_e164 == normalized))
    lead = res.scalar_one_or_none()
    return LeadOut.model_validate(lead) if lead else None


@router.post("", response_model=LeadOut, status_code=status.HTTP_201_CREATED)
async def create_lead(
    payload: LeadCreate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> LeadOut:
    try:
        lead, is_new = await get_or_create_lead_by_phone(
            db,
            payload.phone,
            source=payload.source,
            preferred_language=payload.preferred_language,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    if not is_new:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Lead with this phone already exists")

    lead.name = payload.name
    lead.email = str(payload.email) if payload.email else None
    lead.requirement = payload.requirement
    lead.notes = payload.notes
    # Attribute creator if manual
    res = await db.execute(select(StageHistory).where(StageHistory.lead_id == lead.id))
    first_hist = res.scalars().first()
    if first_hist:
        first_hist.changed_by_type = "user"
        first_hist.changed_by_id = user.id
    await db.commit()
    await db.refresh(lead)
    return LeadOut.model_validate(lead)


@router.get("/{lead_id}", response_model=LeadDetailOut)
async def get_lead_detail(
    lead_id: uuid.UUID,
    _user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> LeadDetailOut:
    res = await db.execute(
        select(Lead)
        .options(
            selectinload(Lead.calls),
            selectinload(Lead.appointments),
            selectinload(Lead.stage_history),
            selectinload(Lead.follow_ups),
        )
        .where(Lead.id == lead_id)
    )
    lead = res.scalar_one_or_none()
    if not lead:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lead not found")
    return LeadDetailOut.model_validate(lead)


@router.patch("/{lead_id}", response_model=LeadOut)
async def update_lead(
    lead_id: uuid.UUID,
    payload: LeadUpdate,
    _user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> LeadOut:
    res = await db.execute(select(Lead).where(Lead.id == lead_id))
    lead = res.scalar_one_or_none()
    if not lead:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lead not found")
    data = payload.model_dump(exclude_unset=True)
    if "email" in data and data["email"] is not None:
        data["email"] = str(data["email"])
    for k, v in data.items():
        setattr(lead, k, v)
    await db.commit()
    await db.refresh(lead)
    return LeadOut.model_validate(lead)


@router.post("/{lead_id}/stage", response_model=LeadOut)
async def change_lead_stage(
    lead_id: uuid.UUID,
    payload: LeadStageChange,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> LeadOut:
    res = await db.execute(select(Lead).where(Lead.id == lead_id))
    lead = res.scalar_one_or_none()
    if not lead:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lead not found")
    await transition_lead_stage(
        db,
        lead,
        payload.to_stage,
        changed_by_type="user",
        changed_by_id=user.id,
        reason=payload.reason or "Updated via CRM dashboard",
    )
    await db.commit()
    await db.refresh(lead)
    return LeadOut.model_validate(lead)


@router.delete("/{lead_id}/erase", response_model=LeadOut)
async def dpdp_erase_lead(
    lead_id: uuid.UUID,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> LeadOut:
    """DPDP Act right-to-erasure endpoint (admin only)."""
    res = await db.execute(select(Lead).where(Lead.id == lead_id))
    lead = res.scalar_one_or_none()
    if not lead:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lead not found")
    await erase_lead_pii(db, lead, actor_id=admin.id)
    await db.commit()
    await db.refresh(lead)
    return LeadOut.model_validate(lead)
