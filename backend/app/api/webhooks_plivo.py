from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime
from urllib.parse import urlencode
from xml.sax.saxutils import escape as xml_escape

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Request,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.security import (
    normalize_phone_e164,
    reconstruct_public_url,
    verify_plivo_v3_signature,
)
from app.db.models import Call, CallStatus
from app.db.session import get_db
from app.services.crm_service import (
    create_follow_up,
    estimate_call_cost_inr,
    get_or_create_lead_by_phone,
)
from app.voice.pipeline import run_pipecat_plivo_call

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/webhooks/plivo", tags=["plivo-webhooks"])


def _verify_http_webhook(request: Request, form_dict: dict[str, str]) -> None:
    settings = get_settings()
    if not settings.verify_plivo_webhooks:
        return
    if not settings.plivo_auth_token:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="PLIVO_AUTH_TOKEN missing; refusing unverified webhook",
        )
    sig = request.headers.get("X-Plivo-Signature-V3", "")
    nonce = request.headers.get("X-Plivo-Signature-V3-Nonce", "")
    public_url = reconstruct_public_url(
        str(request.url), dict(request.headers), settings.public_base_url
    )
    if not verify_plivo_v3_signature("POST", public_url, nonce, sig, settings.plivo_auth_token, form_dict):
        logger.warning("Rejected invalid Plivo V3 HTTP signature")
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Invalid Plivo signature")


@router.post("/answer")
async def plivo_answer(request: Request) -> Response:
    """Plivo inbound Answer URL: verifies V3 signature and opens bidirectional 8 kHz stream."""
    return await _build_stream_answer(request, direction="inbound")


@router.post("/outbound-answer")
async def plivo_outbound_answer(request: Request) -> Response:
    """Plivo outbound Answer URL: verifies V3 signature and opens bidirectional 8 kHz stream."""
    return await _build_stream_answer(request, direction="outbound")


async def _build_stream_answer(request: Request, *, direction: str) -> Response:
    settings = get_settings()
    form = await request.form()
    form_dict = {k: str(v) for k, v in form.items()}
    _verify_http_webhook(request, form_dict)

    call_uuid = form_dict.get("CallUUID", "")
    request_uuid = form_dict.get("RequestUUID", "")
    call_id_param = request.query_params.get("call_id", "")
    from_phone = form_dict.get("From", "")
    to_phone = form_dict.get("To", settings.plivo_from_number)

    ws_base = settings.public_base_url.rstrip("/").replace("https://", "wss://").replace("http://", "ws://")
    qs_params = {"call_uuid": call_uuid, "from": from_phone, "to": to_phone, "direction": direction}
    if request_uuid:
        qs_params["request_uuid"] = request_uuid
    if call_id_param:
        qs_params["call_id"] = call_id_param
    qs = urlencode(qs_params)
    ws_url = xml_escape(f"{ws_base}/webhooks/plivo/ws?{qs}")
    record_xml = ""
    if settings.record_call_audio:
        cb_url = xml_escape(f"{settings.public_base_url.rstrip('/')}/webhooks/plivo/recording")
        record_xml = f'<Record recordSession="true" redirect="false" callbackUrl="{cb_url}" maxLength="900" />'

    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        "<Response>"
        f"{record_xml}"
        f'<Stream bidirectional="true" keepCallAlive="true" contentType="audio/x-l16;rate=8000">{ws_url}</Stream>'
        "</Response>"
    )
    return Response(content=xml, media_type="application/xml")


@router.post("/transfer")
async def plivo_transfer(request: Request) -> Response:
    """Return Plivo XML to dial the configured human handover number."""
    settings = get_settings()
    form = await request.form()
    form_dict = {k: str(v) for k, v in form.items()}
    _verify_http_webhook(request, form_dict)

    target = xml_escape(settings.human_handover_phone)
    caller_id = xml_escape(settings.plivo_from_number or form_dict.get("To", ""))
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        "<Response>"
        f'<Dial callerId="{caller_id}" timeout="30"><Number>{target}</Number></Dial>'
        "</Response>"
    )
    return Response(content=xml, media_type="application/xml")


@router.post("/hangup")
async def plivo_hangup(request: Request, db: AsyncSession = Depends(get_db)) -> dict[str, str]:
    """Plivo Hangup/Missed/Failed callback (idempotent by CallUUID)."""
    form = await request.form()
    form_dict = {k: str(v) for k, v in form.items()}
    _verify_http_webhook(request, form_dict)

    call_uuid = form_dict.get("CallUUID", "")
    request_uuid = form_dict.get("RequestUUID", "")
    call_id_param = request.query_params.get("call_id", "")
    call_status_raw = (form_dict.get("CallStatus") or "").lower()
    duration = int(form_dict.get("Duration") or form_dict.get("BillDuration") or 0)
    from_raw = form_dict.get("From", "")
    to_raw = form_dict.get("To", "")

    call = None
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
            provider="plivo",
            provider_call_uuid=call_uuid,
            from_phone=from_e164,
            to_phone=to_raw,
            status=CallStatus.missed if call_status_raw in ("no-answer", "busy", "cancel") else CallStatus.failed,
            outcome=call_status_raw or "hangup",
            duration_seconds=duration,
            estimated_cost_inr=estimate_call_cost_inr(duration),
            ended_at=datetime.now(UTC),
        )
        db.add(call)
        await db.flush()
        await create_follow_up(
            db,
            reason="missed_call",
            lead_id=lead.id,
            call_id=call.id,
            notes=f"Plivo hangup status={call_status_raw}",
        )
        await db.commit()
    elif call:
        call.duration_seconds = duration or call.duration_seconds
        call.estimated_cost_inr = estimate_call_cost_inr(call.duration_seconds)
        if call.status == CallStatus.in_progress:
            if call_status_raw in ("no-answer", "busy", "cancel"):
                call.status = CallStatus.missed
            elif call_status_raw == "failed":
                call.status = CallStatus.failed
            else:
                call.status = CallStatus.completed
        call.ended_at = call.ended_at or datetime.now(UTC)
        await db.commit()
    return {"status": "ok"}


@router.websocket("/ws")
async def plivo_stream_ws(websocket: WebSocket) -> None:
    """Bidirectional Plivo Audio Stream WebSocket wired to Pipecat + Sarvam."""
    settings = get_settings()
    if settings.verify_plivo_webhooks:
        sig = websocket.headers.get("x-plivo-signature-v3", "")
        nonce = websocket.headers.get("x-plivo-signature-v3-nonce", "")
        stream_url = reconstruct_public_url(
            str(websocket.url), dict(websocket.headers), settings.public_base_url
        )
        if not verify_plivo_v3_signature("GET", stream_url, nonce, sig, settings.plivo_auth_token):
            await websocket.close(code=4003, reason="Invalid Plivo signature")
            return

    await websocket.accept()
    call_uuid = websocket.query_params.get("call_uuid", "")
    request_uuid = websocket.query_params.get("request_uuid", "")
    existing_call_id = websocket.query_params.get("call_id", "")
    from_phone = websocket.query_params.get("from", "")
    to_phone = websocket.query_params.get("to", settings.plivo_from_number)
    direction = websocket.query_params.get("direction", "inbound")
    stream_id = websocket.headers.get("x-plivo-stream-id", call_uuid or "stream")

    try:
        await run_pipecat_plivo_call(
            websocket=websocket,
            stream_id=stream_id,
            call_uuid=call_uuid,
            request_uuid=request_uuid,
            existing_call_id=existing_call_id,
            from_phone=from_phone,
            to_phone=to_phone,
            direction=direction,
        )
    except WebSocketDisconnect:
        logger.info("Plivo WebSocket disconnected cleanly for %s", call_uuid)
    except Exception:
        logger.exception("Error in Plivo voice pipeline for %s", call_uuid)
        await websocket.close(code=1011, reason="Voice pipeline error")
