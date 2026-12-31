from __future__ import annotations

import asyncio
import logging
import uuid
from dataclasses import dataclass
from typing import Protocol

from app.core.config import Settings, get_settings

logger = logging.getLogger(__name__)


class TelephonyError(RuntimeError):
    """Raised when initiating an outbound call via the telephony provider fails."""


@dataclass
class OutboundCallResult:
    provider: str
    provider_call_uuid: str
    status: str


class TelephonyProvider(Protocol):
    async def initiate_outbound_call(
        self,
        *,
        to_phone: str,
        from_phone: str,
        answer_url: str,
        hangup_url: str,
    ) -> OutboundCallResult: ...


class MockTelephonyProvider:
    """In-memory telephony provider for local dev and automated tests (never places real calls)."""

    def __init__(self) -> None:
        self.initiated_calls: list[dict[str, str]] = []
        self.fail_next_call: str | None = None

    async def initiate_outbound_call(
        self,
        *,
        to_phone: str,
        from_phone: str,
        answer_url: str,
        hangup_url: str,
    ) -> OutboundCallResult:
        if self.fail_next_call:
            msg = self.fail_next_call
            self.fail_next_call = None
            raise TelephonyError(msg)
        call_uuid = f"mock-out-{uuid.uuid4().hex[:12]}"
        self.initiated_calls.append(
            {
                "call_uuid": call_uuid,
                "to_phone": to_phone,
                "from_phone": from_phone,
                "answer_url": answer_url,
                "hangup_url": hangup_url,
            }
        )
        return OutboundCallResult(provider="mock", provider_call_uuid=call_uuid, status="ringing")


class PlivoTelephonyProvider:
    """Production Plivo outbound call initiator."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    async def initiate_outbound_call(
        self,
        *,
        to_phone: str,
        from_phone: str,
        answer_url: str,
        hangup_url: str,
    ) -> OutboundCallResult:
        if not (self.settings.plivo_auth_id and self.settings.plivo_auth_token):
            raise TelephonyError("PLIVO_AUTH_ID and PLIVO_AUTH_TOKEN are required for outbound calls.")
        if not from_phone:
            raise TelephonyError("PLIVO_FROM_NUMBER is required as caller ID for outbound calls.")

        def _create() -> str:
            import plivo  # type: ignore

            client = plivo.RestClient(self.settings.plivo_auth_id, self.settings.plivo_auth_token)
            resp = client.calls.create(
                from_=from_phone,
                to_=to_phone,
                answer_url=answer_url,
                answer_method="POST",
                hangup_url=hangup_url,
                hangup_method="POST",
            )
            return str(getattr(resp, "request_uuid", "") or getattr(resp, "call_uuid", "") or uuid.uuid4().hex)

        try:
            req_uuid = await asyncio.to_thread(_create)
            return OutboundCallResult(provider="plivo", provider_call_uuid=req_uuid, status="queued")
        except Exception as exc:
            logger.exception("Plivo outbound call initiation failed")
            raise TelephonyError(f"Plivo outbound call failed: {exc}") from exc


class SuperfoneTelephonyProvider:
    """Superfone Voice Platform API (SFVoPI) outbound call initiator."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    async def initiate_outbound_call(
        self,
        *,
        to_phone: str,
        from_phone: str,
        answer_url: str,
        hangup_url: str,
    ) -> OutboundCallResult:
        if not self.settings.superfone_api_key:
            raise TelephonyError("SUPERFONE_API_KEY is required for Superfone outbound calls.")
        sender = from_phone or self.settings.superfone_from_number
        if not sender:
            raise TelephonyError("SUPERFONE_FROM_NUMBER is required as caller ID for Superfone outbound calls.")

        import httpx

        url = f"{self.settings.superfone_base_url.rstrip('/')}/sfvopi/calls"
        payload = {
            "from": sender,
            "to": to_phone,
            "answer_url": answer_url,
            "answer_method": "POST",
            "hangup_url": hangup_url,
            "hangup_method": "POST",
        }
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.post(
                    url,
                    headers={
                        "X-API-Key": self.settings.superfone_api_key,
                        "Content-Type": "application/json",
                    },
                    json=payload,
                )
            if resp.status_code >= 400:
                raise TelephonyError(f"Superfone API error ({resp.status_code}): {resp.text}")
            body = resp.json()
            data = body.get("data") or {}
            req_uuid = str(data.get("request_uuid") or uuid.uuid4().hex)
            return OutboundCallResult(
                provider="superfone",
                provider_call_uuid=req_uuid,
                status=str(data.get("status") or "queued"),
            )
        except TelephonyError:
            raise
        except Exception as exc:
            logger.exception("Superfone outbound call initiation failed")
            raise TelephonyError(f"Superfone outbound call failed: {exc}") from exc


class DisabledProductionTelephonyProvider:
    """Fails clearly in production when TELEPHONY_PROVIDER is left as mock."""

    async def initiate_outbound_call(
        self,
        *,
        to_phone: str,
        from_phone: str,
        answer_url: str,
        hangup_url: str,
    ) -> OutboundCallResult:
        raise TelephonyError(
            "Outbound calling is disabled in production because TELEPHONY_PROVIDER is set to 'mock'. "
            "Configure TELEPHONY_PROVIDER=plivo or TELEPHONY_PROVIDER=superfone to place real calls."
        )


_mock_telephony_singleton = MockTelephonyProvider()
_disabled_prod_singleton = DisabledProductionTelephonyProvider()


def get_telephony_provider(settings: Settings | None = None) -> TelephonyProvider:
    s = settings or get_settings()
    if s.telephony_provider == "plivo":
        return PlivoTelephonyProvider(s)
    if s.telephony_provider == "superfone":
        return SuperfoneTelephonyProvider(s)
    if s.environment == "production":
        return _disabled_prod_singleton
    return _mock_telephony_singleton


def get_mock_telephony() -> MockTelephonyProvider:
    return _mock_telephony_singleton
