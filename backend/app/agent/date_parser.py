"""Natural-language date and time parsing for appointment queries."""
from __future__ import annotations

import re
from datetime import UTC, date, datetime, timedelta

from app.agent.patterns import (
    DATE_ISO_RE,
    EARLIER_RE,
    PART_OF_DAY_RE,
    TIME_QUERY_RE,
    WEEKDAY_MAP,
)
from app.services.business_config import get_business_tz


def parse_date_time_query(
    text: str, tz_name: str
) -> tuple[date | None, tuple[int, int] | None, str | None, bool]:
    """Parse natural date, time, part-of-day, or earlier-slot requests in business timezone."""
    low = text.lower()
    today_local = datetime.now(UTC).astimezone(get_business_tz()).date()
    req_date: date | None = None

    if m := DATE_ISO_RE.search(text):
        try:
            req_date = date.fromisoformat(m.group(1))
        except ValueError:
            req_date = None
    elif "tomorrow" in low or "రేపు" in text or "कल" in text:
        req_date = today_local + timedelta(days=1)
    elif "today" in low or "ఈరోజు" in text or "आज" in text:
        req_date = today_local
    else:
        for name, wd in WEEKDAY_MAP.items():
            if re.search(rf"\b{name}\b", low):
                delta = (wd - today_local.weekday()) % 7
                req_date = today_local + timedelta(days=delta)
                break

    req_time: tuple[int, int] | None = None
    if tm := TIME_QUERY_RE.search(low):
        h_str = tm.group(1) or tm.group(4) or tm.group(7)
        m_str = tm.group(2) or tm.group(5) or "0"
        ampm = (tm.group(3) or tm.group(6) or tm.group(8) or "").lower()
        hour = int(h_str)
        minute = int(m_str)
        if 0 <= hour <= 23 and 0 <= minute < 60:
            if ampm == "pm" and hour < 12:
                hour += 12
            elif ampm == "am" and hour == 12:
                hour = 0
            elif not ampm and 1 <= hour <= 7:
                hour += 12
            req_time = (hour, minute)

    part_of_day = pm.group(1).lower() if (pm := PART_OF_DAY_RE.search(low)) else None
    wants_earlier = bool(EARLIER_RE.search(low))
    return req_date, req_time, part_of_day, wants_earlier
