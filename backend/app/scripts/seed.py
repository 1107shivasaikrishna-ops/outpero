from __future__ import annotations

import argparse
import asyncio
import logging

from sqlalchemy import select

from app.core.config import get_settings
from app.core.security import hash_password
from app.db.models import Call, CallStatus, LeadStage, Service, User, UserRole
from app.db.session import AsyncSessionLocal
from app.services.crm_service import (
    append_transcript_turn,
    create_follow_up,
    get_or_create_lead_by_phone,
    transition_lead_stage,
)

logger = logging.getLogger(__name__)

# Neutral placeholder services with price_inr=None so the agent NEVER invents prices.
# Edit these in the Dashboard or via /api/services with your real business catalog.
DEFAULT_SERVICES = [
    {
        "code": "consultation",
        "name": "General Consultation",
        "description": "30-minute discovery call or in-person consultation",
        "duration_minutes": 30,
        "price_inr": None,
    },
    {
        "code": "followup",
        "name": "Follow-up Visit",
        "description": "Quick 15-minute follow-up or review session",
        "duration_minutes": 15,
        "price_inr": None,
    },
    {
        "code": "detailed_session",
        "name": "Detailed Service Session",
        "description": "60-minute full assessment or service appointment",
        "duration_minutes": 60,
        "price_inr": None,
    },
]


async def seed(demo: bool = False) -> None:
    settings = get_settings()
    async with AsyncSessionLocal() as db:
        # 1. Admin user
        res = await db.execute(select(User).where(User.email == settings.admin_email.lower()))
        if not res.scalar_one_or_none():
            db.add(
                User(
                    email=settings.admin_email.lower(),
                    password_hash=hash_password(settings.admin_password),
                    full_name=settings.admin_name,
                    role=UserRole.admin,
                )
            )
            print(f"[seed] Created admin user: {settings.admin_email}")
        else:
            print(f"[seed] Admin user already exists: {settings.admin_email}")

        # 2. Default services
        for item in DEFAULT_SERVICES:
            svc_res = await db.execute(select(Service).where(Service.code == item["code"]))
            if not svc_res.scalar_one_or_none():
                db.add(Service(**item))
                print(f"[seed] Created service: {item['code']}")

        await db.commit()

        # 3. Optional demo leads & calls for previewing the dashboard
        if demo:
            lead, is_new = await get_or_create_lead_by_phone(
                db, "+919876543211", preferred_language="te-IN"
            )
            if is_new:
                lead.name = "Lakshmi Narayana"
                lead.email = "lakshmi.demo@example.com"
                lead.requirement = "General Consultation"
                lead.consent_recorded = True
                await transition_lead_stage(
                    db, lead, LeadStage.qualified, changed_by_type="agent", reason="Demo lead qualified"
                )
                call = Call(
                    lead_id=lead.id,
                    from_phone=lead.phone_e164,
                    to_phone=settings.plivo_from_number or "+918000000000",
                    status=CallStatus.completed,
                    language_detected="te-IN",
                    duration_seconds=135,
                    summary="Caller requested a consultation tomorrow evening in Telugu.",
                    outcome="qualified",
                    estimated_cost_inr=5.0,
                )
                db.add(call)
                await db.flush()
                await append_transcript_turn(db, call.id, "agent", "నమస్కారం! నేను మీ AI అసిస్టెంట్‌ని.", language="te-IN")
                await append_transcript_turn(db, call.id, "caller", "నా పేరు లక్ష్మీ నారాయణ, అపాయింట్‌మెంట్ కావాలి.", language="te-IN")

            missed_lead, m_new = await get_or_create_lead_by_phone(
                db, "+919876543212", preferred_language="hi-IN"
            )
            if m_new:
                missed_lead.name = "Rajesh Sharma"
                m_call = Call(
                    lead_id=missed_lead.id,
                    from_phone=missed_lead.phone_e164,
                    to_phone=settings.plivo_from_number or "+918000000000",
                    status=CallStatus.missed,
                    language_detected="hi-IN",
                    error_message="Caller disconnected before greeting finished",
                    outcome="dropped",
                )
                db.add(m_call)
                await db.flush()
                await create_follow_up(
                    db,
                    reason="missed_call",
                    lead_id=missed_lead.id,
                    call_id=m_call.id,
                    notes="Demo missed call — call back requested",
                )
            await db.commit()
            print("[seed] Demo CRM data ready.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed initial admin user and services")
    parser.add_argument("--demo", action="store_true", help="Also insert sample leads and calls")
    args = parser.parse_args()
    asyncio.run(seed(demo=args.demo))


if __name__ == "__main__":
    main()
