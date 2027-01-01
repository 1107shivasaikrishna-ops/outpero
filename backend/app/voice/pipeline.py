"""
Phase 4: Pipecat + Sarvam AI (Saaras v4 STT + Bulbul v4 Flash TTS) + Plivo 8 kHz stream.

This module bridges Plivo's bidirectional WebSocket audio stream directly into
our shared `agent_engine` so phone calls obey the EXACT same readback, pricing,
double-booking, idempotency, and 2-strike handover guarantees as Phase 3 text chat.
"""
from __future__ import annotations

import asyncio
import logging
import os
import uuid

from fastapi import WebSocket

from app.agent.core import agent_engine
from app.core.config import get_settings
from app.db.session import AsyncSessionLocal

logger = logging.getLogger(__name__)


def _voice_for_language(lang: str) -> str:
    s = get_settings()
    if lang == "hi-IN":
        return s.sarvam_tts_voice_hi
    if lang == "te-IN":
        return s.sarvam_tts_voice_te
    return s.sarvam_tts_voice_en


async def transfer_plivo_call(call_uuid: str, handover_phone: str) -> bool:
    """Trigger live call transfer on Plivo via REST API to XML handover endpoint."""
    settings = get_settings()
    if not (settings.plivo_auth_id and settings.plivo_auth_token and call_uuid):
        return False
    try:
        import plivo  # type: ignore

        client = plivo.RestClient(settings.plivo_auth_id, settings.plivo_auth_token)
        transfer_url = f"{settings.public_base_url.rstrip('/')}/webhooks/plivo/transfer?to={handover_phone}"
        await asyncio.to_thread(
            client.calls.update,
            call_uuid=call_uuid,
            legs="aleg",
            aleg_url=transfer_url,
            aleg_method="POST",
        )
        return True
    except Exception:
        logger.exception("Failed to transfer Plivo call %s", call_uuid)
        return False


async def run_pipecat_plivo_call(
    *,
    websocket: WebSocket,
    stream_id: str,
    call_uuid: str,
    request_uuid: str = "",
    existing_call_id: str = "",
    from_phone: str,
    to_phone: str,
    direction: str = "inbound",
) -> None:
    """Run a live bidirectional Plivo audio session through Pipecat + Sarvam + AgentEngine."""
    settings = get_settings()
    if not settings.sarvam_api_key:
        raise RuntimeError("SARVAM_API_KEY is required for live voice calls.")

    # Imported lazily so Phase 1–3 backend runs cleanly without heavy audio deps.
    from pipecat.audio.vad.silero import SileroVADAnalyzer  # type: ignore[import-not-found]
    from pipecat.frames.frames import EndFrame, TextFrame, TranscriptionFrame  # type: ignore[import-not-found]
    from pipecat.pipeline.pipeline import Pipeline  # type: ignore[import-not-found]
    from pipecat.pipeline.runner import PipelineRunner  # type: ignore[import-not-found]
    from pipecat.pipeline.task import PipelineParams, PipelineTask  # type: ignore[import-not-found]
    from pipecat.processors.audio.vad_processor import VADProcessor  # type: ignore[import-not-found]
    from pipecat.processors.frame_processor import FrameDirection, FrameProcessor  # type: ignore[import-not-found]
    from pipecat.serializers.plivo import PlivoFrameSerializer  # type: ignore[import-not-found]
    from pipecat.services.sarvam.stt import SarvamRealtimeSTTService  # type: ignore[import-not-found]
    from pipecat.services.sarvam.tts import SarvamTTSService  # type: ignore[import-not-found]
    from pipecat.transports.websocket.fastapi import (  # type: ignore[import-not-found]
        FastAPIWebsocketParams,
        FastAPIWebsocketTransport,
    )
    from pipecat.turns.user_turn_processor import UserTurnProcessor  # type: ignore[import-not-found]
    from pipecat.turns.user_turn_strategies import ExternalUserTurnStrategies  # type: ignore[import-not-found]

    customer_phone = from_phone if direction == "inbound" else to_phone
    business_phone = to_phone if direction == "inbound" else from_phone

    parsed_call_id: uuid.UUID | None = None
    if existing_call_id:
        try:
            parsed_call_id = uuid.UUID(existing_call_id)
        except ValueError:
            parsed_call_id = None

    # Start shared CRM + Agent session (creates/reuses lead, call, disclosure greeting)
    async with AsyncSessionLocal() as db:
        session, greeting, _lead = await agent_engine.start_session(
            db,
            phone=customer_phone,
            provider="plivo",
            provider_call_uuid=call_uuid,
            request_uuid=request_uuid or None,
            existing_call_id=parsed_call_id,
            to_phone=business_phone,
            direction=direction,
        )

    class AgentEngineProcessor(FrameProcessor):
        """Adapts Pipecat TranscriptionFrames to our shared AgentEngine (with barge-in)."""

        def __init__(self, session_id: str, plivo_call_uuid: str) -> None:
            super().__init__()
            self._session_id = session_id
            self._plivo_call_uuid = plivo_call_uuid
            self._turn_lock = asyncio.Lock()

        async def _run_turn(self, text: str):
            async with self._turn_lock:
                async with AsyncSessionLocal() as db:
                    return await agent_engine.handle_message(db, self._session_id, text)

        async def process_frame(self, frame, direction: FrameDirection):
            await super().process_frame(frame, direction)
            if isinstance(frame, TranscriptionFrame) and frame.text.strip():
                result = await asyncio.shield(self._run_turn(frame.text.strip()))
                await self.push_frame(TextFrame(result.reply))
                if result.handover_triggered:
                    transferred = await transfer_plivo_call(
                        self._plivo_call_uuid, settings.human_handover_phone
                    )
                    if not transferred:
                        logger.warning(
                            "Live transfer unavailable for call %s; follow-up task already logged",
                            self._plivo_call_uuid,
                        )
                    await self.push_frame(EndFrame())
                return
            await self.push_frame(frame, direction)

    serializer = PlivoFrameSerializer(
        stream_id=stream_id,
        call_id=call_uuid,
        auth_id=settings.plivo_auth_id,
        auth_token=settings.plivo_auth_token,
    )
    transport = FastAPIWebsocketTransport(
        websocket=websocket,
        params=FastAPIWebsocketParams(
            audio_in_enabled=True,
            audio_out_enabled=True,
            add_wav_header=False,
            serializer=serializer,
        ),
    )

    stt = SarvamRealtimeSTTService(
        api_key=settings.sarvam_api_key or os.getenv("SARVAM_API_KEY", ""),
        settings=SarvamRealtimeSTTService.Settings(
            model=settings.sarvam_stt_model,
            language=None,  # Auto-detect EN / TE / HI per utterance
            stream_type="fast",
        ),
    )
    tts = SarvamTTSService(
        api_key=settings.sarvam_api_key or os.getenv("SARVAM_API_KEY", ""),
        settings=SarvamTTSService.Settings(
            model=settings.sarvam_tts_model,
            voice=_voice_for_language(session.language),
            language=session.language,
            min_buffer_size=30,  # Low first-audio latency (<250ms target)
        ),
    )
    vad = VADProcessor(vad_analyzer=SileroVADAnalyzer())
    turns = UserTurnProcessor(user_turn_strategies=ExternalUserTurnStrategies())
    agent_proc = AgentEngineProcessor(session.session_id, call_uuid)

    pipeline = Pipeline([transport.input(), vad, stt, turns, agent_proc, tts, transport.output()])
    task = PipelineTask(
        pipeline,
        params=PipelineParams(
            audio_in_sample_rate=8000,
            audio_out_sample_rate=8000,
        ),
    )

    # Speak the upfront AI + DPDP disclosure greeting immediately upon stream start
    await task.queue_frames([TextFrame(greeting)])

    runner = PipelineRunner(handle_sigint=False)
    try:
        await runner.run(task)
    finally:
        async with AsyncSessionLocal() as db:
            await agent_engine.end_session(db, session.session_id)
