"""Initial CRM schema with PostgreSQL btree_gist double-booking constraint.

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-24
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0001_initial_schema"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    is_pg = bind.dialect.name == "postgresql"

    if is_pg:
        op.execute("CREATE EXTENSION IF NOT EXISTS pgcrypto")
        op.execute("CREATE EXTENSION IF NOT EXISTS btree_gist")

    op.create_table(
        "users",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("email", sa.String(255), nullable=False, unique=True),
        sa.Column("password_hash", sa.Text(), nullable=False),
        sa.Column("full_name", sa.String(200), nullable=False),
        sa.Column("role", sa.Enum("admin", "staff", name="user_role", native_enum=False), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_users_email", "users", ["email"], unique=True)

    op.create_table(
        "services",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("code", sa.String(64), nullable=False, unique=True),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("duration_minutes", sa.Integer(), nullable=False),
        sa.Column("price_inr", sa.Numeric(10, 2), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("duration_minutes > 0", name="ck_services_duration_positive"),
    )

    op.create_table(
        "leads",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("phone_e164", sa.String(20), nullable=False, unique=True),
        sa.Column("name", sa.String(200), nullable=True),
        sa.Column("email", sa.String(255), nullable=True),
        sa.Column("preferred_language", sa.String(10), nullable=False, server_default="en-IN"),
        sa.Column("requirement", sa.Text(), nullable=True),
        sa.Column(
            "stage",
            sa.Enum(
                "new", "contacted", "qualified", "booked", "completed", "won", "lost",
                name="lead_stage", native_enum=False,
            ),
            nullable=False,
            server_default="new",
        ),
        sa.Column("source", sa.String(50), nullable=False, server_default="inbound_call"),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("consent_recorded", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("consent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("erased_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "preferred_language IN ('en-IN', 'te-IN', 'hi-IN')", name="ck_leads_preferred_language"
        ),
    )
    op.create_index("ix_leads_phone_e164", "leads", ["phone_e164"], unique=True)
    op.create_index("ix_leads_stage", "leads", ["stage"])

    op.create_table(
        "calls",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("lead_id", sa.Uuid(), sa.ForeignKey("leads.id", ondelete="SET NULL"), nullable=True),
        sa.Column("provider", sa.String(32), nullable=False, server_default="plivo"),
        sa.Column("provider_call_uuid", sa.String(128), nullable=True, unique=True),
        sa.Column("direction", sa.String(16), nullable=False, server_default="inbound"),
        sa.Column("from_phone", sa.String(20), nullable=False),
        sa.Column("to_phone", sa.String(20), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "in_progress", "completed", "missed", "failed", "transferred",
                name="call_status", native_enum=False,
            ),
            nullable=False,
            server_default="in_progress",
        ),
        sa.Column("language_detected", sa.String(10), nullable=True),
        sa.Column("duration_seconds", sa.Integer(), nullable=True),
        sa.Column("recording_url", sa.Text(), nullable=True),
        sa.Column("recording_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("outcome", sa.String(64), nullable=True),
        sa.Column("stuck_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("transferred_to", sa.String(32), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("estimated_cost_inr", sa.Numeric(8, 4), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_calls_lead_id", "calls", ["lead_id"])
    op.create_index("idx_calls_status_started", "calls", ["status", "started_at"])

    op.create_table(
        "transcripts",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("call_id", sa.Uuid(), sa.ForeignKey("calls.id", ondelete="CASCADE"), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("speaker", sa.String(16), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("language", sa.String(10), nullable=True),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("call_id", "seq", name="uq_transcripts_call_seq"),
        sa.CheckConstraint("speaker IN ('caller', 'agent', 'system', 'tool')", name="ck_transcripts_speaker"),
    )
    op.create_index("ix_transcripts_call_id", "transcripts", ["call_id"])

    op.create_table(
        "appointments",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("lead_id", sa.Uuid(), sa.ForeignKey("leads.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("call_id", sa.Uuid(), sa.ForeignKey("calls.id", ondelete="SET NULL"), nullable=True),
        sa.Column("service_id", sa.Uuid(), sa.ForeignKey("services.id", ondelete="SET NULL"), nullable=True),
        sa.Column("resource_id", sa.String(64), nullable=False, server_default="default"),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("attendee_email", sa.String(255), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "pending", "confirmed", "calendar_failed", "cancelled", "completed",
                name="appointment_status", native_enum=False,
            ),
            nullable=False,
            server_default="pending",
        ),
        sa.Column("idempotency_key", sa.String(255), nullable=False, unique=True),
        sa.Column("google_calendar_id", sa.String(255), nullable=True),
        sa.Column("google_event_id", sa.String(255), nullable=True, unique=True),
        sa.Column("calendar_error", sa.Text(), nullable=True),
        sa.Column(
            "email_status",
            sa.Enum("pending", "sent", "failed", name="email_status", native_enum=False),
            nullable=False,
            server_default="pending",
        ),
        sa.Column("email_provider_id", sa.String(255), nullable=True),
        sa.Column("email_error", sa.Text(), nullable=True),
        sa.Column("confirmed_by_caller_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("ends_at > starts_at", name="ck_appointments_time_order"),
    )
    op.create_index("ix_appointments_lead_id", "appointments", ["lead_id"])
    op.create_index("ix_appointments_starts_at", "appointments", ["starts_at"])

    if is_pg:
        # Hard PostgreSQL guarantee against double bookings for active slots
        op.execute(
            """
            ALTER TABLE appointments
            ADD CONSTRAINT ex_appointments_no_overlap
            EXCLUDE USING gist (
                resource_id WITH =,
                tstzrange(starts_at, ends_at, '[)') WITH &&
            ) WHERE (status IN ('pending', 'confirmed', 'calendar_failed'))
            """
        )

    op.create_table(
        "stage_history",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("lead_id", sa.Uuid(), sa.ForeignKey("leads.id", ondelete="CASCADE"), nullable=False),
        sa.Column(
            "from_stage",
            sa.Enum(
                "new", "contacted", "qualified", "booked", "completed", "won", "lost",
                name="lead_stage", native_enum=False,
            ),
            nullable=True,
        ),
        sa.Column(
            "to_stage",
            sa.Enum(
                "new", "contacted", "qualified", "booked", "completed", "won", "lost",
                name="lead_stage", native_enum=False,
            ),
            nullable=False,
        ),
        sa.Column("changed_by_type", sa.String(16), nullable=False),
        sa.Column("changed_by_id", sa.Uuid(), nullable=True),
        sa.Column("call_id", sa.Uuid(), sa.ForeignKey("calls.id", ondelete="SET NULL"), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("changed_by_type IN ('agent', 'user', 'system')", name="ck_stage_history_actor"),
    )
    op.create_index("ix_stage_history_lead_id", "stage_history", ["lead_id"])

    op.create_table(
        "follow_ups",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("lead_id", sa.Uuid(), sa.ForeignKey("leads.id", ondelete="CASCADE"), nullable=True),
        sa.Column("call_id", sa.Uuid(), sa.ForeignKey("calls.id", ondelete="SET NULL"), nullable=True),
        sa.Column("appointment_id", sa.Uuid(), sa.ForeignKey("appointments.id", ondelete="SET NULL"), nullable=True),
        sa.Column("assigned_to", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("reason", sa.String(64), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "status",
            sa.Enum("open", "in_progress", "done", "cancelled", name="follow_up_status", native_enum=False),
            nullable=False,
            server_default="open",
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_follow_ups_lead_id", "follow_ups", ["lead_id"])


def downgrade() -> None:
    op.drop_table("follow_ups")
    op.drop_table("stage_history")
    op.drop_table("appointments")
    op.drop_table("transcripts")
    op.drop_table("calls")
    op.drop_table("leads")
    op.drop_table("services")
    op.drop_table("users")
