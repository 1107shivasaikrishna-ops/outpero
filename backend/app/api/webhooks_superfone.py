"""Superfone Voice Platform API (SFVoPI) webhooks & WebSocket stream endpoint.

Spec source: https://docs.superfone.dev/docs/sfvopi/
Authentication: custom static secret header (Authorization: Bearer <secret> or X-Webhook-Secret)
per Superfone Event Notifications documentation (no built-in HMAC signature header).
"""
from __future__ import annotations

import hmac
import logging
import uuid
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlencode

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Request,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.security import normalize_phone_e164
from app.db.models import Call, CallStatus
from app.db.session import get_db
from app.services.crm_service import (
    create_follow_up,
    estimate_call_cost_inr,
    get_or_create_lead_by_phone,
)
from app.voice.superfone_serializer import run_pipecat_superfone_call

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/webhooks/superfone", tags=["superfone-webhooks"])


def _verify_superfone_webhook(request: Request) -> None:
    settings = get_settings()
    if not settings.verify_superfone_webhooks:
        return
    expected = settings.superfone_webhook_secret
    if not expected:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="SUPERFONE_WEBHOOK_SECRET missing; refusing unverified webhook",
        )
    auth = request.headers.get("Authorization", "")
    bearer = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
    provided = (
        bearer
        or request.headers.get("X-Webhook-Secret", "").strip()
        or request.query_params.get("token", "").strip()
    )
    if not provided or not hmac.compare_digest(provided, expected):
        logger.warning("Rejected invalid Superfone webhook secret")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid Superfone webhook secret",
        )


def _map_superfone_status(raw: str) -> CallStatus:
    val = (raw or "").strip().upper()
    if val in ("NO_ANSWER", "BUSY", "CANCELED", "CANCELLED"):
        return CallStatus.missed
    if val == "FAILED":
        return CallStatus.failed
    return CallStatus.completed


@router.post("/answer")
async def superfone_answer(request: Request) -> dict[str, Any]:
    """SFVoPI inbound Answer webhook: returns Stream JSON for bidirectional audio."""
    return await _build_stream_response(request, default_direction="INBOUND")


@router.post("/outbound-answer")
async def superfone_outbound_answer(request: Request) -> dict[str, Any]:
    """SFVoPI outbound Answer webhook: returns Stream JSON for bidirectional audio."""
    return await _build_stream_response(request, default_direction="OUTBOUND")


async def _build_stream_response(request: Request, *, default_direction: str) -> dict[str, Any]:
    _verify_superfone_webhook(request)
    settings = get_settings()
    payload: dict[str, Any] = await request.json()

    call_uuid = str(payload.get("call_uuid") or "")
    request_uuid = str(payload.get("request_uuid") or "")
    call_id_param = request.query_params.get("call_id", "")
    from_phone = str(payload.get("from") or "")
    to_phone = str(payload.get("to") or settings.superfone_from_number)
    direction = str(payload.get("direction") or default_direction).lower()

    ws_base = settings.public_base_url.rstrip("/").replace("https://", "wss://").replace("http://", "ws://")
    qs_params = {"call_uuid": call_uuid, "from": from_phone, "to": to_phone, "direction": direction}
    if request_uuid:
        qs_params["request_uuid"] = request_uuid
    if call_id_param:
        qs_params["call_id"] = call_id_param

    extra_headers: dict[str, str] = {}
    if settings.superfone_webhook_secret:
        extra_headers["X-Webhook-Secret"] = settings.superfone_webhook_secret
        # Also include token in query string in case Superfone strips custom WS headers.
        qs_params["token"] = settings.superfone_webhook_secret

    stream_cfg: dict[str, Any] = {
        "url": f"{ws_base}/webhooks/superfone/ws?{urlencode(qs_params)}",
        "codec": "L16",
        "sample_rate": 8000,
        "direction": "BOTH",
        "keep_call_alive": True,
    }
    if extra_headers:
        stream_cfg["extra_headers"] = extra_headers
    return {"stream": stream_cfg}


@router.post("/hangup")
async def superfone_hangup(request: Request, db: AsyncSession = Depends(get_db)) -> dict[str, str]:
    """SFVoPI Hangup callback (idempotent by call_uuid / request_uuid / call_id)."""
    _verify_superfone_webhook(request)
    payload: dict[str, Any] = await request.json()

    call_uuid = str(payload.get("call_uuid") or "").strip()
    request_uuid = str(payload.get("request_uuid") or "").strip()
    call_id_param = request.query_params.get("call_id", "").strip()
    status_raw = str(payload.get("call_status") or "").strip()
    duration = int(payload.get("duration") or 0)
    from_raw = str(payload.get("from") or "").strip()
    to_raw = str(payload.get("to") or "").strip()
    direction = str(payload.get("direction") or "INBOUND").lower()

    call: Call | None = None
    if call_uuid:
        call = (await db.execute(select(Call).where(Call.provider_call_uuid == call_uuid))).scalar_one_or_none()
    if not call and request_uuid:
        call = (await db.execute(select(Call).where(Call.provider_call_uuid == request_uuid))).scalar_one_or_none()
    if not call and call_id_param:
        try:
            call = (await db.execute(select(Call).where(Call.id == uuid.UUID(call_id_param)))).scalar_one_or_none()
        except ValueError:
            call = None

    if not call and call_uuid and from_raw:
        try:
            from_e164 = normalize_phone_e164(from_raw)
        except ValueError:
            from_e164 = from_raw
        lead, _ = await get_or_create_lead_by_phone(db, from_e164, source="inbound_call")
        call = Call(
            lead_id=lead.id,
            provider="superfone",
            provider_call_uuid=call_uuid,
            direction=direction if direction in ("inbound", "outbound") else "inbound",
            from_phone=from_e164,
            to_phone=to_raw,
            status=_map_superfone_status(status_raw),
            outcome=status_raw.lower() or "hangup",
            duration_seconds=duration,
            estimated_cost_inr=estimate_call_cost_inr(duration),
            ended_at=datetime.now(UTC),
        )
        db.add(call)
        await db.flush()
        if call.status in (CallStatus.missed, CallStatus.failed):
            await create_follow_up(
                db,
                reason="missed_call",
                lead_id=lead.id,
                call_id=call.id,
                notes=f"Superfone hangup status={status_raw}",
            )
        await db.commit()
    elif call:
        if call_uuid and call.provider_call_uuid != call_uuid:
            call.provider_call_uuid = call_uuid
        call.duration_seconds = duration or call.duration_seconds
        call.estimated_cost_inr = estimate_call_cost_inr(call.duration_seconds)
        if call.status == CallStatus.in_progress:
            call.status = _map_superfone_status(status_raw)
        call.ended_at = call.ended_at or datetime.now(UTC)
        await db.commit()

    return {"status": "ok"}


@router.websocket("/ws")
async def superfone_stream_ws(websocket: WebSocket) -> None:
    """Bidirectional Superfone SFVoPI WebSocket stream wired to Pipecat + Sarvam + AgentEngine."""
    settings = get_settings()
    if settings.verify_superfone_webhooks:
        expected = settings.superfone_webhook_secret
        auth = websocket.headers.get("authorization", "")
        bearer = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
        provided = (
            bearer
            or websocket.headers.get("x-webhook-secret", "").strip()
            or websocket.query_params.get("token", "").strip()
        )
        if not expected or not provided or not hmac.compare_digest(provided, expected):
            logger.warning("Rejected Superfone WebSocket: missing/invalid webhook secret")
            await websocket.close(code=4003, reason="Invalid Superfone webhook secret")
            return

    await websocket.accept()
    call_uuid = websocket.query_params.get("call_uuid", "")
    request_uuid = websocket.query_params.get("request_uuid", "")
    existing_call_id = websocket.query_params.get("call_id", "")
    from_phone = websocket.query_params.get("from", "")
    to_phone = websocket.query_params.get("to", settings.superfone_from_number)
    direction = websocket.query_params.get("direction", "inbound")

    try:
        await run_pipecat_superfone_call(
            websocket=websocket,
            call_uuid=call_uuid,
            request_uuid=request_uuid,
            existing_call_id=existing_call_id,
            from_phone=from_phone,
            to_phone=to_phone,
            direction=direction,
        )
    except WebSocketDisconnect:
        logger.info("Superfone WebSocket disconnected cleanly for %s", call_uuid)
    except Exception:
        logger.exception("Error in Superfone voice pipeline for %s", call_uuid)
        await websocket.close(code=1011, reason="Voice pipeline error")
