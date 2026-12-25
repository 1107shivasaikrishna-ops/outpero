from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import get_current_user
from app.db.models import (
    Appointment,
    AppointmentStatus,
    Call,
    CallStatus,
    FollowUp,
    FollowUpStatus,
    Lead,
    LeadStage,
    User,
)
from app.db.session import get_db
from app.schemas.crm import DashboardSummaryOut, LeadOut, PipelineColumn
from app.services.business_config import get_business_tz

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])

ORDERED_STAGES = [
    LeadStage.new,
    LeadStage.contacted,
    LeadStage.qualified,
    LeadStage.booked,
    LeadStage.completed,
    LeadStage.won,
    LeadStage.lost,
]


@router.get("/pipeline", response_model=DashboardSummaryOut)
async def get_pipeline_summary(
    _user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> DashboardSummaryOut:
    tz = get_business_tz()
    now_utc = datetime.now(UTC)
    today_start_local = now_utc.astimezone(tz).replace(hour=0, minute=0, second=0, microsecond=0)
    today_start_utc = today_start_local.astimezone(UTC)

    leads_res = await db.execute(select(Lead).order_by(Lead.updated_at.desc()))
    all_leads = list(leads_res.scalars().all())
    grouped: dict[LeadStage, list[LeadOut]] = {s: [] for s in ORDERED_STAGES}
    for lead in all_leads:
        grouped[lead.stage].append(LeadOut.model_validate(lead))

    calls_today = int(
        (await db.execute(select(func.count(Call.id)).where(Call.started_at >= today_start_utc))).scalar_one()
    )
    upcoming_bookings = int(
        (
            await db.execute(
                select(func.count(Appointment.id)).where(
                    Appointment.starts_at >= now_utc,
                    Appointment.status.in_(
                        [AppointmentStatus.pending, AppointmentStatus.confirmed, AppointmentStatus.calendar_failed]
                    ),
                )
            )
        ).scalar_one()
    )
    missed_or_failed = int(
        (
            await db.execute(
                select(func.count(Call.id)).where(Call.status.in_([CallStatus.missed, CallStatus.failed]))
            )
        ).scalar_one()
    )
    open_follow_ups = int(
        (
            await db.execute(
                select(func.count(FollowUp.id)).where(
                    FollowUp.status.in_([FollowUpStatus.open, FollowUpStatus.in_progress])
                )
            )
        ).scalar_one()
    )

    columns = [
        PipelineColumn(stage=s, count=len(grouped[s]), leads=grouped[s]) for s in ORDERED_STAGES
    ]
    return DashboardSummaryOut(
        total_leads=len(all_leads),
        calls_today=calls_today,
        upcoming_bookings=upcoming_bookings,
        missed_or_failed_calls=missed_or_failed,
        open_follow_ups=open_follow_ups,
        columns=columns,
    )
