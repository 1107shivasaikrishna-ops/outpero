from __future__ import annotations

import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import get_current_user
from app.db.models import FollowUp, FollowUpStatus, User
from app.db.session import get_db
from app.schemas.crm import FollowUpCreate, FollowUpOut, FollowUpUpdate

router = APIRouter(prefix="/api/follow-ups", tags=["follow-ups"])


@router.get("", response_model=list[FollowUpOut])
async def list_follow_ups(
    status_filter: FollowUpStatus | None = Query(default=None, alias="status"),
    open_only: bool = False,
    _user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[FollowUpOut]:
    query = select(FollowUp).order_by(FollowUp.created_at.desc())
    if open_only:
        query = query.where(FollowUp.status.in_([FollowUpStatus.open, FollowUpStatus.in_progress]))
    elif status_filter:
        query = query.where(FollowUp.status == status_filter)
    res = await db.execute(query)
    return [FollowUpOut.model_validate(f) for f in res.scalars().all()]


@router.post("", response_model=FollowUpOut, status_code=status.HTTP_201_CREATED)
async def create_follow_up_item(
    payload: FollowUpCreate,
    _user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> FollowUpOut:
    item = FollowUp(**payload.model_dump())
    db.add(item)
    await db.commit()
    await db.refresh(item)
    return FollowUpOut.model_validate(item)


@router.patch("/{follow_up_id}", response_model=FollowUpOut)
async def update_follow_up(
    follow_up_id: uuid.UUID,
    payload: FollowUpUpdate,
    _user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> FollowUpOut:
    res = await db.execute(select(FollowUp).where(FollowUp.id == follow_up_id))
    item = res.scalar_one_or_none()
    if not item:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Follow-up not found")
    for k, v in payload.model_dump(exclude_unset=True).items():
        setattr(item, k, v)
    if payload.status == FollowUpStatus.done and item.resolved_at is None:
        item.resolved_at = datetime.now(UTC)
    await db.commit()
    await db.refresh(item)
    return FollowUpOut.model_validate(item)
