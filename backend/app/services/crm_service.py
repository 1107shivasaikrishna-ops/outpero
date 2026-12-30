from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.security import normalize_phone_e164
from app.db.models import (
    AgentSessionRecord,
    Appointment,
    Call,
    CallStatus,
    FollowUp,
    FollowUpStatus,
    Lead,
    LeadStage,
    StageHistory,
    Transcript,
)

# Estimated blended variable cost per call minute (Plivo + Sarvam Saaras v4 + Bulbul v4 Flash + LLM)
DEFAULT_COST_PER_MIN_INR = 2.00


def estimate_call_cost_inr(duration_seconds: int | None) -> float:
    if not duration_seconds or duration_seconds <= 0:
        return 0.0
    # Plivo uses a 30-second pulse; round up to 0.5-min increments for conservative estimate
    pulses = (duration_seconds + 29) // 30
    minutes = pulses * 0.5
    return round(minutes * DEFAULT_COST_PER_MIN_INR, 4)


async def get_or_create_lead_by_phone(
    db: AsyncSession,
    phone: str,
    *,
    source: str = "inbound_call",
    preferred_language: str = "en-IN",
    call_id: uuid.UUID | None = None,
) -> tuple[Lead, bool]:
    """Return (lead, is_new). Normalizes phone to E.164."""
    phone_e164 = normalize_phone_e164(phone)
    result = await db.execute(select(Lead).where(Lead.phone_e164 == phone_e164))
    existing = result.scalar_one_or_none()
    if existing:
        return existing, False

    lead = Lead(
        phone_e164=phone_e164,
        preferred_language=preferred_language,
        source=source,
        stage=LeadStage.new,
    )
    try:
        async with db.begin_nested():
            db.add(lead)
            await db.flush()
    except IntegrityError:
        # Concurrent request created the same normalized phone_e164 first — reuse it safely.
        winner = (await db.execute(select(Lead).where(Lead.phone_e164 == phone_e164))).scalar_one()
        return winner, False

    db.add(
        StageHistory(
            lead_id=lead.id,
            from_stage=None,
            to_stage=LeadStage.new,
            changed_by_type="agent" if source == "inbound_call" else "system",
            call_id=call_id,
            reason="Lead created from first contact",
        )
    )
    await db.flush()
    return lead, True


async def transition_lead_stage(
    db: AsyncSession,
    lead: Lead,
    to_stage: LeadStage,
    *,
    changed_by_type: str = "system",
    changed_by_id: uuid.UUID | None = None,
    call_id: uuid.UUID | None = None,
    reason: str | None = None,
) -> Lead:
    """Safely update a lead stage and append an immutable stage_history audit row."""
    if lead.stage == to_stage:
        return lead
    old_stage = lead.stage
    lead.stage = to_stage
    db.add(
        StageHistory(
            lead_id=lead.id,
            from_stage=old_stage,
            to_stage=to_stage,
            changed_by_type=changed_by_type,
            changed_by_id=changed_by_id,
            call_id=call_id,
            reason=reason,
        )
    )
    await db.flush()
    return lead


async def append_transcript_turn(
    db: AsyncSession,
    call_id: uuid.UUID,
    speaker: str,
    text: str,
    *,
    language: str | None = None,
    latency_ms: int | None = None,
) -> Transcript:
    res = await db.execute(select(func.coalesce(func.max(Transcript.seq), 0)).where(Transcript.call_id == call_id))
    next_seq = int(res.scalar_one()) + 1
    entry = Transcript(
        call_id=call_id,
        seq=next_seq,
        speaker=speaker,
        text=text.strip(),
        language=language,
        latency_ms=latency_ms,
    )
    db.add(entry)
    await db.flush()
    return entry


async def create_follow_up(
    db: AsyncSession,
    *,
    reason: str,
    lead_id: uuid.UUID | None = None,
    call_id: uuid.UUID | None = None,
    appointment_id: uuid.UUID | None = None,
    notes: str | None = None,
    due_in_minutes: int = 60,
) -> FollowUp:
    item = FollowUp(
        lead_id=lead_id,
        call_id=call_id,
        appointment_id=appointment_id,
        reason=reason,
        notes=notes,
        due_at=datetime.now(UTC) + timedelta(minutes=due_in_minutes),
        status=FollowUpStatus.open,
    )
    db.add(item)
    await db.flush()
    return item


async def erase_lead_pii(db: AsyncSession, lead: Lead, actor_id: uuid.UUID | None = None) -> Lead:
    """DPDP Act right-to-erasure: anonymize personal identifiers while keeping aggregate audit."""
    now = datetime.now(UTC)
    lead.phone_e164 = f"erased-{lead.id.hex[:12]}"
    lead.name = "[Erased]"
    lead.email = None
    lead.requirement = None
    lead.notes = None
    lead.consent_recorded = False
    lead.erased_at = now

    # Scrub caller transcripts & recordings on this lead's calls
    calls_res = await db.execute(select(Call).where(Call.lead_id == lead.id))
    for call in calls_res.scalars().all():
        call.from_phone = "erased"
        call.recording_url = None
        call.summary = "[Erased per data deletion request]"
        tx_res = await db.execute(select(Transcript).where(Transcript.call_id == call.id))
        for tx in tx_res.scalars().all():
            if tx.speaker == "caller":
                tx.text = "[Erased]"

    # Scrub attendee emails on appointments for this lead (DPDP right to erasure)
    appts_res = await db.execute(select(Appointment).where(Appointment.lead_id == lead.id))
    for appt in appts_res.scalars().all():
        appt.attendee_email = "erased@invalid"

    # Remove persisted agent conversation state for this lead
    await db.execute(delete(AgentSessionRecord).where(AgentSessionRecord.lead_id == lead.id))

    await transition_lead_stage(
        db,
        lead,
        LeadStage.lost,
        changed_by_type="user" if actor_id else "system",
        changed_by_id=actor_id,
        reason="DPDP data erasure request fulfilled",
    )
    return lead


async def apply_retention_cleanup(db: AsyncSession) -> dict[str, int]:
    """Delete expired call recordings & redact old transcripts per DATA_RETENTION_DAYS."""
    settings = get_settings()
    cutoff = datetime.now(UTC) - timedelta(days=settings.data_retention_days)
    res = await db.execute(select(Call).where(Call.started_at < cutoff))
    calls = list(res.scalars().all())
    recordings_cleared = 0
    transcripts_deleted = 0
    for call in calls:
        if call.recording_url:
            call.recording_url = None
            recordings_cleared += 1
        tx_res = await db.execute(select(Transcript).where(Transcript.call_id == call.id))
        for tx in tx_res.scalars().all():
            await db.delete(tx)
            transcripts_deleted += 1
    # Delete expired or retention-past agent sessions
    sess_res = await db.execute(
        delete(AgentSessionRecord).where(
            (AgentSessionRecord.expires_at < datetime.now(UTC))
            | (AgentSessionRecord.updated_at < cutoff)
        )
    )
    sessions_deleted = int(sess_res.rowcount or 0)

    await db.commit()
    return {
        "retention_days": settings.data_retention_days,
        "calls_scanned": len(calls),
        "recordings_cleared": recordings_cleared,
        "transcripts_deleted": transcripts_deleted,
        "sessions_deleted": sessions_deleted,
    }


def is_missed_or_failed(status: CallStatus) -> bool:
    return status in (CallStatus.missed, CallStatus.failed)
