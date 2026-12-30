from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from app.db.models import (
    AppointmentStatus,
    CallStatus,
    EmailStatus,
    FollowUpStatus,
    LeadStage,
    UserRole,
)


# ── Auth ──────────────────────────────────────────────────────────────────────
class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=6)


class RefreshRequest(BaseModel):
    refresh_token: str | None = None


class UserCreate(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8)
    full_name: str = Field(min_length=1, max_length=200)
    role: UserRole = UserRole.staff


class SignupRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    full_name: str = Field(min_length=1, max_length=200)
    email: EmailStr
    password: str = Field(min_length=8)


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: EmailStr
    full_name: str
    role: UserRole
    is_active: bool
    created_at: datetime


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    user: UserOut


# ── Services ──────────────────────────────────────────────────────────────────
class ServiceCreate(BaseModel):
    code: str = Field(min_length=1, max_length=64, pattern=r"^[a-z0-9_\-]+$")
    name: str = Field(min_length=1, max_length=200)
    description: str | None = None
    duration_minutes: int = Field(default=30, gt=0, le=480)
    price_inr: float | None = Field(default=None, ge=0)
    is_active: bool = True


class ServiceUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = None
    duration_minutes: int | None = Field(default=None, gt=0, le=480)
    price_inr: float | None = Field(default=None, ge=0)
    is_active: bool | None = None


class ServiceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    code: str
    name: str
    description: str | None
    duration_minutes: int
    price_inr: float | None
    is_active: bool
    created_at: datetime


# ── Leads ─────────────────────────────────────────────────────────────────────
class LeadCreate(BaseModel):
    phone: str = Field(min_length=8, max_length=25)
    name: str | None = Field(default=None, max_length=200)
    email: EmailStr | None = None
    preferred_language: Literal["en-IN", "te-IN", "hi-IN"] = "en-IN"
    requirement: str | None = None
    source: str = "inbound_call"
    notes: str | None = None


class LeadUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    email: EmailStr | None = None
    preferred_language: Literal["en-IN", "te-IN", "hi-IN"] | None = None
    requirement: str | None = None
    notes: str | None = None


class LeadStageChange(BaseModel):
    to_stage: LeadStage
    reason: str | None = None


class StageHistoryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    lead_id: uuid.UUID
    from_stage: LeadStage | None
    to_stage: LeadStage
    changed_by_type: str
    changed_by_id: uuid.UUID | None
    call_id: uuid.UUID | None
    reason: str | None
    created_at: datetime


class LeadOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    phone_e164: str
    name: str | None
    email: str | None
    preferred_language: str
    requirement: str | None
    stage: LeadStage
    source: str
    notes: str | None
    consent_recorded: bool
    consent_at: datetime | None
    erased_at: datetime | None
    created_at: datetime
    updated_at: datetime


# ── Calls & Transcripts ───────────────────────────────────────────────────────
class TranscriptCreate(BaseModel):
    speaker: Literal["caller", "agent", "system", "tool"]
    text: str = Field(min_length=1)
    language: str | None = None
    latency_ms: int | None = Field(default=None, ge=0)


class TranscriptOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    call_id: uuid.UUID
    seq: int
    speaker: str
    text: str
    language: str | None
    latency_ms: int | None
    created_at: datetime


class CallCreate(BaseModel):
    from_phone: str
    to_phone: str
    provider: str = "plivo"
    provider_call_uuid: str | None = None
    direction: str = "inbound"


class OutboundCallRequest(BaseModel):
    lead_id: uuid.UUID | None = None
    phone: str | None = Field(default=None, min_length=8, max_length=25)
    consent_confirmed: bool = False
    preferred_language: Literal["en-IN", "te-IN", "hi-IN"] = "en-IN"
    reason: str | None = None


class CallUpdate(BaseModel):
    status: CallStatus | None = None
    language_detected: str | None = None
    duration_seconds: int | None = Field(default=None, ge=0)
    summary: str | None = None
    outcome: str | None = None
    stuck_count: int | None = Field(default=None, ge=0)
    transferred_to: str | None = None
    error_message: str | None = None
    estimated_cost_inr: float | None = Field(default=None, ge=0)


class CallOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    lead_id: uuid.UUID | None
    provider: str
    provider_call_uuid: str | None
    direction: str
    from_phone: str
    to_phone: str
    status: CallStatus
    language_detected: str | None
    duration_seconds: int | None
    recording_url: str | None
    summary: str | None
    outcome: str | None
    stuck_count: int
    transferred_to: str | None
    error_message: str | None
    estimated_cost_inr: float | None
    started_at: datetime
    ended_at: datetime | None


class CallDetailOut(CallOut):
    transcripts: list[TranscriptOut] = []
    lead: LeadOut | None = None


# ── Appointments ──────────────────────────────────────────────────────────────
def _require_tz_aware(dt: datetime | None, field_name: str) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError(f"{field_name} must include a timezone offset")
    return dt


class AppointmentCreate(BaseModel):
    lead_id: uuid.UUID
    starts_at: datetime
    ends_at: datetime | None = None
    service_id: uuid.UUID | None = None
    attendee_email: EmailStr
    resource_id: str = "default"
    call_id: uuid.UUID | None = None
    idempotency_key: str | None = None
    confirmed_by_caller: bool = False

    @field_validator("starts_at")
    @classmethod
    def _starts_at_tz(cls, v: datetime) -> datetime:
        return _require_tz_aware(v, "starts_at")  # type: ignore[return-value]

    @field_validator("ends_at")
    @classmethod
    def _ends_at_tz(cls, v: datetime | None) -> datetime | None:
        return _require_tz_aware(v, "ends_at")


class AppointmentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    lead_id: uuid.UUID
    call_id: uuid.UUID | None
    service_id: uuid.UUID | None
    resource_id: str
    starts_at: datetime
    ends_at: datetime
    attendee_email: str
    status: AppointmentStatus
    idempotency_key: str
    google_calendar_id: str | None
    google_event_id: str | None
    calendar_error: str | None
    email_status: EmailStatus
    email_provider_id: str | None
    email_error: str | None
    confirmed_by_caller_at: datetime | None
    created_at: datetime
    updated_at: datetime
    lead_name: str | None = None
    lead_phone: str | None = None
    service_name: str | None = None


class AppointmentReschedule(BaseModel):
    starts_at: datetime
    ends_at: datetime | None = None

    @field_validator("starts_at")
    @classmethod
    def _starts_at_tz(cls, v: datetime) -> datetime:
        return _require_tz_aware(v, "starts_at")  # type: ignore[return-value]

    @field_validator("ends_at")
    @classmethod
    def _ends_at_tz(cls, v: datetime | None) -> datetime | None:
        return _require_tz_aware(v, "ends_at")


class PublicBookingRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    phone: str = Field(min_length=8, max_length=25)
    email: EmailStr
    service_id: uuid.UUID | None = None
    starts_at: datetime
    ends_at: datetime | None = None
    preferred_language: Literal["en-IN", "te-IN", "hi-IN"] = "en-IN"
    consent_confirmed: bool = False
    booking_attempt_id: str | None = Field(default=None, max_length=128)

    @field_validator("starts_at")
    @classmethod
    def _starts_at_tz(cls, v: datetime) -> datetime:
        return _require_tz_aware(v, "starts_at")  # type: ignore[return-value]


class PublicBookingResponse(BaseModel):
    appointment_id: uuid.UUID
    starts_at: datetime
    ends_at: datetime
    status: AppointmentStatus
    email_status: EmailStatus
    message: str


class SlotOption(BaseModel):
    starts_at: datetime
    ends_at: datetime
    label_local: str


# ── Follow-ups ────────────────────────────────────────────────────────────────
class FollowUpCreate(BaseModel):
    lead_id: uuid.UUID | None = None
    call_id: uuid.UUID | None = None
    appointment_id: uuid.UUID | None = None
    reason: str = Field(min_length=1, max_length=64)
    notes: str | None = None
    due_at: datetime | None = None


class FollowUpUpdate(BaseModel):
    status: FollowUpStatus | None = None
    notes: str | None = None
    assigned_to: uuid.UUID | None = None


class FollowUpOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    lead_id: uuid.UUID | None
    call_id: uuid.UUID | None
    appointment_id: uuid.UUID | None
    assigned_to: uuid.UUID | None
    reason: str
    notes: str | None
    due_at: datetime | None
    status: FollowUpStatus
    created_at: datetime
    resolved_at: datetime | None


class LeadDetailOut(LeadOut):
    calls: list[CallOut] = []
    appointments: list[AppointmentOut] = []
    stage_history: list[StageHistoryOut] = []
    follow_ups: list[FollowUpOut] = []


# ── Dashboard ─────────────────────────────────────────────────────────────────
class PipelineColumn(BaseModel):
    stage: LeadStage
    count: int
    leads: list[LeadOut]


class DashboardSummaryOut(BaseModel):
    total_leads: int
    calls_today: int
    upcoming_bookings: int
    missed_or_failed_calls: int
    open_follow_ups: int
    columns: list[PipelineColumn]


# ── Chat Agent (Phase 3) ──────────────────────────────────────────────────────
class ChatStartRequest(BaseModel):
    phone: str = "+919876500001"
    language: Literal["en-IN", "te-IN", "hi-IN"] | None = None


class ChatMessageRequest(BaseModel):
    session_id: str
    message: str = Field(min_length=1, max_length=2000)


class ChatResponse(BaseModel):
    session_id: str
    call_id: uuid.UUID
    lead_id: uuid.UUID
    reply: str
    language: str
    state: str
    stuck_count: int
    handover_triggered: bool
    appointment: AppointmentOut | None = None
    offered_slots: list[SlotOption] = []
    lead_stage: LeadStage
