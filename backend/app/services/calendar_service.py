from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

from app.core.config import Settings, get_settings

logger = logging.getLogger(__name__)


class CalendarError(RuntimeError):
    """Raised when calendar free/busy lookup or event creation fails."""


@dataclass
class CalendarEventResult:
    calendar_id: str
    event_id: str
    html_link: str | None = None
    already_existed: bool = False


class CalendarProvider(Protocol):
    async def get_busy_intervals(
        self, start_utc: datetime, end_utc: datetime
    ) -> list[tuple[datetime, datetime]]: ...

    async def create_event(
        self,
        *,
        booking_id: str,
        summary: str,
        description: str,
        starts_at: datetime,
        ends_at: datetime,
        attendee_email: str,
        timezone_name: str,
    ) -> CalendarEventResult: ...

    async def update_event(
        self,
        *,
        event_id: str,
        starts_at: datetime,
        ends_at: datetime,
        timezone_name: str,
    ) -> CalendarEventResult: ...

    async def delete_event(self, *, event_id: str) -> None: ...


def deterministic_google_event_id(booking_id: str) -> str:
    """Google Calendar event IDs allow lowercase [a-v0-9], length 5..1024."""
    digest = hashlib.sha256(booking_id.encode("utf-8")).hexdigest()[:32]
    # Map hex (0-9a-f) straight into allowed base32hex subset (0-9a-f is valid in [a-v0-9])
    return f"aicall{digest}"


class MockCalendarProvider:
    """Deterministic in-memory provider for local development and automated tests."""

    def __init__(self, calendar_id: str = "mock-primary") -> None:
        self.calendar_id = calendar_id
        self.events: dict[str, tuple[datetime, datetime, CalendarEventResult]] = {}
        self.external_busy: list[tuple[datetime, datetime]] = []
        self.fail_next_create: str | None = None
        self.fail_next_update: str | None = None
        self.fail_next_delete: str | None = None
        self.fail_next_freebusy: str | None = None
        self.create_call_count: int = 0

    async def get_busy_intervals(
        self, start_utc: datetime, end_utc: datetime
    ) -> list[tuple[datetime, datetime]]:
        if self.fail_next_freebusy:
            msg = self.fail_next_freebusy
            self.fail_next_freebusy = None
            raise CalendarError(msg)
        busy: list[tuple[datetime, datetime]] = []
        for s, e in self.external_busy:
            su = s.astimezone(UTC) if s.tzinfo else s.replace(tzinfo=UTC)
            eu = e.astimezone(UTC) if e.tzinfo else e.replace(tzinfo=UTC)
            if su < end_utc and eu > start_utc:
                busy.append((su, eu))
        for s, e, _ in self.events.values():
            su = s.astimezone(UTC) if s.tzinfo else s.replace(tzinfo=UTC)
            eu = e.astimezone(UTC) if e.tzinfo else e.replace(tzinfo=UTC)
            if su < end_utc and eu > start_utc:
                busy.append((su, eu))
        return busy

    async def create_event(
        self,
        *,
        booking_id: str,
        summary: str,
        description: str,
        starts_at: datetime,
        ends_at: datetime,
        attendee_email: str,
        timezone_name: str,
    ) -> CalendarEventResult:
        if self.fail_next_create:
            msg = self.fail_next_create
            self.fail_next_create = None
            raise CalendarError(msg)
        event_id = deterministic_google_event_id(booking_id)
        if event_id in self.events:
            return CalendarEventResult(
                calendar_id=self.calendar_id,
                event_id=event_id,
                html_link=f"https://calendar.google.com/mock/{event_id}",
                already_existed=True,
            )
        self.create_call_count += 1
        result = CalendarEventResult(
            calendar_id=self.calendar_id,
            event_id=event_id,
            html_link=f"https://calendar.google.com/mock/{event_id}",
            already_existed=False,
        )
        self.events[event_id] = (starts_at, ends_at, result)
        return result

    async def update_event(
        self,
        *,
        event_id: str,
        starts_at: datetime,
        ends_at: datetime,
        timezone_name: str,
    ) -> CalendarEventResult:
        if self.fail_next_update:
            msg = self.fail_next_update
            self.fail_next_update = None
            raise CalendarError(msg)
        existing = self.events.get(event_id)
        result = (
            existing[2]
            if existing
            else CalendarEventResult(
                calendar_id=self.calendar_id,
                event_id=event_id,
                html_link=f"https://calendar.google.com/mock/{event_id}",
                already_existed=True,
            )
        )
        self.events[event_id] = (starts_at, ends_at, result)
        return result

    async def delete_event(self, *, event_id: str) -> None:
        if self.fail_next_delete:
            msg = self.fail_next_delete
            self.fail_next_delete = None
            raise CalendarError(msg)
        self.events.pop(event_id, None)


class GoogleCalendarProvider:
    """Production Google Calendar API client (Service Account or OAuth2 refresh token)."""

    SCOPES = ["https://www.googleapis.com/auth/calendar"]

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.calendar_id = settings.google_calendar_id or "primary"

    def _build_service(self):
        from google.oauth2 import service_account
        from google.oauth2.credentials import Credentials
        from googleapiclient.discovery import build

        if self.settings.google_service_account_json:
            info = json.loads(self.settings.google_service_account_json)
            creds = service_account.Credentials.from_service_account_info(info, scopes=self.SCOPES)
        elif self.settings.google_service_account_file:
            creds = service_account.Credentials.from_service_account_file(
                self.settings.google_service_account_file, scopes=self.SCOPES
            )
        elif (
            self.settings.google_client_id
            and self.settings.google_client_secret
            and self.settings.google_refresh_token
        ):
            creds = Credentials(
                token=None,
                refresh_token=self.settings.google_refresh_token,
                token_uri="https://oauth2.googleapis.com/token",
                client_id=self.settings.google_client_id,
                client_secret=self.settings.google_client_secret,
                scopes=self.SCOPES,
            )
        else:
            raise CalendarError(
                "Google Calendar credentials are missing. Provide Service Account JSON/file "
                "or OAuth2 client_id/client_secret/refresh_token in .env."
            )
        return build("calendar", "v3", credentials=creds, cache_discovery=False)

    async def get_busy_intervals(
        self, start_utc: datetime, end_utc: datetime
    ) -> list[tuple[datetime, datetime]]:
        import asyncio

        def _query() -> list[tuple[datetime, datetime]]:
            service = self._build_service()
            body = {
                "timeMin": start_utc.astimezone(UTC).isoformat(),
                "timeMax": end_utc.astimezone(UTC).isoformat(),
                "items": [{"id": self.calendar_id}],
            }
            resp = service.freebusy().query(body=body).execute()
            busy_items = resp.get("calendars", {}).get(self.calendar_id, {}).get("busy", [])
            intervals: list[tuple[datetime, datetime]] = []
            for item in busy_items:
                s = datetime.fromisoformat(item["start"].replace("Z", "+00:00"))
                e = datetime.fromisoformat(item["end"].replace("Z", "+00:00"))
                intervals.append((s, e))
            return intervals

        try:
            return await asyncio.to_thread(_query)
        except CalendarError:
            raise
        except Exception as exc:
            logger.exception("Google Calendar freebusy failed")
            raise CalendarError(f"Calendar availability check failed: {exc}") from exc

    async def create_event(
        self,
        *,
        booking_id: str,
        summary: str,
        description: str,
        starts_at: datetime,
        ends_at: datetime,
        attendee_email: str,
        timezone_name: str,
    ) -> CalendarEventResult:
        import asyncio

        from googleapiclient.errors import HttpError

        event_id = deterministic_google_event_id(booking_id)

        def _insert() -> CalendarEventResult:
            service = self._build_service()
            body = {
                "id": event_id,
                "iCalUID": f"{event_id}@aicaller.local",
                "summary": summary,
                "description": description,
                "start": {"dateTime": starts_at.astimezone(UTC).isoformat(), "timeZone": timezone_name},
                "end": {"dateTime": ends_at.astimezone(UTC).isoformat(), "timeZone": timezone_name},
                "attendees": [{"email": attendee_email}],
            }
            try:
                created = (
                    service.events()
                    .insert(calendarId=self.calendar_id, body=body, sendUpdates="none")
                    .execute()
                )
                return CalendarEventResult(
                    calendar_id=self.calendar_id,
                    event_id=created["id"],
                    html_link=created.get("htmlLink"),
                    already_existed=False,
                )
            except HttpError as exc:
                # 409 Conflict means the deterministic event ID already exists (retry-safe!)
                if getattr(exc, "resp", None) and exc.resp.status == 409:
                    existing = service.events().get(calendarId=self.calendar_id, eventId=event_id).execute()
                    return CalendarEventResult(
                        calendar_id=self.calendar_id,
                        event_id=existing["id"],
                        html_link=existing.get("htmlLink"),
                        already_existed=True,
                    )
                raise

        try:
            return await asyncio.to_thread(_insert)
        except CalendarError:
            raise
        except Exception as exc:
            logger.exception("Google Calendar insert failed")
            raise CalendarError(f"Calendar booking failed: {exc}") from exc

    async def update_event(
        self,
        *,
        event_id: str,
        starts_at: datetime,
        ends_at: datetime,
        timezone_name: str,
    ) -> CalendarEventResult:
        import asyncio

        def _patch() -> CalendarEventResult:
            service = self._build_service()
            body = {
                "start": {"dateTime": starts_at.astimezone(UTC).isoformat(), "timeZone": timezone_name},
                "end": {"dateTime": ends_at.astimezone(UTC).isoformat(), "timeZone": timezone_name},
            }
            updated = (
                service.events()
                .patch(calendarId=self.calendar_id, eventId=event_id, body=body, sendUpdates="none")
                .execute()
            )
            return CalendarEventResult(
                calendar_id=self.calendar_id,
                event_id=updated["id"],
                html_link=updated.get("htmlLink"),
                already_existed=True,
            )

        try:
            return await asyncio.to_thread(_patch)
        except CalendarError:
            raise
        except Exception as exc:
            logger.exception("Google Calendar update failed")
            raise CalendarError(f"Calendar reschedule failed: {exc}") from exc

    async def delete_event(self, *, event_id: str) -> None:
        import asyncio

        from googleapiclient.errors import HttpError

        def _delete() -> None:
            service = self._build_service()
            try:
                service.events().delete(
                    calendarId=self.calendar_id, eventId=event_id, sendUpdates="none"
                ).execute()
            except HttpError as exc:
                if getattr(exc, "resp", None) and exc.resp.status in (404, 410):
                    return
                raise

        try:
            await asyncio.to_thread(_delete)
        except CalendarError:
            raise
        except Exception as exc:
            logger.exception("Google Calendar delete failed")
            raise CalendarError(f"Calendar cancellation failed: {exc}") from exc


_mock_calendar_singleton = MockCalendarProvider()


def get_calendar_provider(settings: Settings | None = None) -> CalendarProvider:
    s = settings or get_settings()
    if s.google_calendar_provider == "google":
        return GoogleCalendarProvider(s)
    return _mock_calendar_singleton


def get_mock_calendar() -> MockCalendarProvider:
    return _mock_calendar_singleton
