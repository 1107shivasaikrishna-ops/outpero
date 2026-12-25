from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.db.models import Service


def parse_time_range(spec: str) -> tuple[time, time] | None:
    """Parse 'HH:MM-HH:MM' into (start_time, end_time). Returns None if blank."""
    raw = (spec or "").strip()
    if not raw:
        return None
    start_s, end_s = raw.split("-", 1)
    sh, sm = [int(x) for x in start_s.strip().split(":")]
    eh, em = [int(x) for x in end_s.strip().split(":")]
    return time(sh, sm), time(eh, em)


def get_business_tz(settings: Settings | None = None) -> ZoneInfo:
    s = settings or get_settings()
    return ZoneInfo(s.business_timezone)


def generate_candidate_slots(
    start_date: date | None = None,
    duration_minutes: int | None = None,
    days_ahead: int | None = None,
    now_utc: datetime | None = None,
    settings: Settings | None = None,
) -> list[tuple[datetime, datetime]]:
    """Generate bookable UTC (start, end) intervals strictly inside business hours."""
    s = settings or get_settings()
    tz = get_business_tz(s)
    now_local = (now_utc or datetime.now(UTC)).astimezone(tz)
    min_start_local = now_local + timedelta(minutes=s.min_notice_minutes)

    slot_len = timedelta(minutes=duration_minutes or s.default_slot_minutes)
    lunch = parse_time_range(s.business_lunch_break)
    first_day = start_date or now_local.date()
    total_days = min(days_ahead or s.booking_window_days, s.booking_window_days)

    slots: list[tuple[datetime, datetime]] = []
    for offset in range(total_days + 1):
        day = first_day + timedelta(days=offset)
        hours = parse_time_range(s.weekly_hours.get(day.weekday(), ""))
        if not hours:
            continue
        open_dt = datetime.combine(day, hours[0], tzinfo=tz)
        close_dt = datetime.combine(day, hours[1], tzinfo=tz)
        lunch_start = datetime.combine(day, lunch[0], tzinfo=tz) if lunch else None
        lunch_end = datetime.combine(day, lunch[1], tzinfo=tz) if lunch else None

        cursor = open_dt
        while cursor + slot_len <= close_dt:
            end_dt = cursor + slot_len
            overlaps_lunch = (
                lunch_start is not None
                and lunch_end is not None
                and cursor < lunch_end
                and end_dt > lunch_start
            )
            if not overlaps_lunch and cursor >= min_start_local:
                slots.append((cursor.astimezone(UTC), end_dt.astimezone(UTC)))
            cursor += slot_len
    return slots


def format_slot_local(dt_utc: datetime, settings: Settings | None = None) -> str:
    """Human-friendly local label, e.g. 'Thu 25 Dec, 10:30 AM IST'."""
    tz = get_business_tz(settings)
    local_dt = dt_utc.astimezone(tz)
    return local_dt.strftime("%a %d %b, %I:%M %p %Z")


def format_hours_summary(settings: Settings | None = None) -> str:
    s = settings or get_settings()
    names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    parts = []
    for i, name in enumerate(names):
        spec = s.weekly_hours.get(i, "").strip()
        parts.append(f"{name}: {spec or 'Closed'}")
    lunch = s.business_lunch_break.strip()
    lunch_note = f" (Lunch break: {lunch})" if lunch else ""
    return "; ".join(parts) + lunch_note + f" [{s.business_timezone}]"


async def load_active_services(db: AsyncSession) -> list[Service]:
    res = await db.execute(select(Service).where(Service.is_active.is_(True)).order_by(Service.name))
    return list(res.scalars().all())


def services_ground_truth_text(services: list[Service]) -> str:
    if not services:
        return "No specific services configured yet. Offer a general consultation slot and tell callers the team will confirm pricing."
    lines = []
    for svc in services:
        price_str = f"₹{float(svc.price_inr):.0f}" if svc.price_inr is not None else "Price confirmed by our team (DO NOT invent a price)"
        desc = f" — {svc.description}" if svc.description else ""
        lines.append(f"- {svc.name} (code={svc.code}, {svc.duration_minutes} min, {price_str}){desc}")
    return "\n".join(lines)
