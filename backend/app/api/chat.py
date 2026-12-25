from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.core import agent_engine
from app.core.security import get_current_user
from app.db.models import User
from app.db.session import get_db
from app.schemas.crm import (
    AppointmentOut,
    ChatMessageRequest,
    ChatResponse,
    ChatStartRequest,
    SlotOption,
)

router = APIRouter(prefix="/api/chat", tags=["chat-agent"])


@router.post("/start", response_model=ChatResponse)
async def start_chat(
    payload: ChatStartRequest,
    _user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ChatResponse:
    try:
        session, greeting, lead = await agent_engine.start_session(
            db, phone=payload.phone, language=payload.language, provider="chat"
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return ChatResponse(
        session_id=session.session_id,
        call_id=session.call_id,
        lead_id=session.lead_id,
        reply=greeting,
        language=session.language,
        state=session.state,
        stuck_count=session.stuck_count,
        handover_triggered=session.handover_triggered,
        lead_stage=lead.stage,
    )


@router.post("/message", response_model=ChatResponse)
async def send_chat_message(
    payload: ChatMessageRequest,
    _user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ChatResponse:
    try:
        result = await agent_engine.handle_message(db, payload.session_id, payload.message)
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    session = agent_engine.get_session(payload.session_id)
    assert session is not None
    return ChatResponse(
        session_id=session.session_id,
        call_id=session.call_id,
        lead_id=session.lead_id,
        reply=result.reply,
        language=result.language,
        state=result.state,
        stuck_count=result.stuck_count,
        handover_triggered=result.handover_triggered,
        appointment=AppointmentOut.model_validate(result.appointment) if result.appointment else None,
        offered_slots=[SlotOption(starts_at=s, ends_at=e, label_local=lbl) for s, e, lbl in result.offered_slots],
        lead_stage=result.lead_stage,
    )


@router.post("/{session_id}/end")
async def end_chat(
    session_id: str,
    _user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, str]:
    call = await agent_engine.end_session(db, session_id)
    if not call:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    return {"status": call.status.value, "outcome": call.outcome or ""}
