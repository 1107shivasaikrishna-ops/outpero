"""Superfone SFVoPI WebSocket JSON/L16 audio frame helpers and Pipecat runner.

Protocol reference: https://docs.superfone.dev/docs/sfvopi/audio-streaming/websocket-protocol
Audio: 16-bit signed little-endian linear PCM (L16), 8000 Hz, mono, base64-encoded JSON frames.
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import time
import uuid
from typing import Any

from fastapi import WebSocket

from app.agent.core import agent_engine
from app.core.config import get_settings
from app.db.session import AsyncSessionLocal

logger = logging.getLogger(__name__)


def encode_play_audio(pcm_bytes: bytes, *, sample_rate: int = 8000) -> str:
    """Encode raw L16 PCM bytes into an SFVoPI `playAudio` JSON command."""
    return json.dumps(
        {
            "event": "playAudio",
            "media": {
                "payload": base64.b64encode(pcm_bytes).decode("ascii"),
                "contentType": "audio/x-l16",
                "sampleRate": sample_rate,
            },
        }
    )


def encode_clear_audio() -> str:
    """Tell SFVoPI to immediately stop queued audio playback (for barge-in/interruption)."""
    return json.dumps({"event": "clearAudio"})


def encode_hangup() -> str:
    return json.dumps({"event": "hangup"})


def encode_transfer(to_phone: str, *, reason: str = "Caller requested human agent") -> str:
    return json.dumps(
        {
            "event": "transfer",
            "to": to_phone,
            "reason": reason,
            "hold": True,
        }
    )


def decode_sfvopi_event(raw_text: str) -> tuple[str, dict[str, Any]]:
    """Parse an incoming SFVoPI WebSocket JSON frame."""
    data = json.loads(raw_text)
    if not isinstance(data, dict):
        return "", {}
    return str(data.get("event") or ""), data


def decode_media_payload(event_data: dict[str, Any]) -> bytes:
    """Extract raw audio bytes from an SFVoPI `media` event."""
    media = event_data.get("media") or {}
    payload = media.get("payload") or ""
    if not payload:
        return b""
    return base64.b64decode(payload)


def _voice_for_language(lang: str) -> str:
    s = get_settings()
    if lang == "hi-IN":
        return s.sarvam_tts_voice_hi
    if lang == "te-IN":
        return s.sarvam_tts_voice_te
    return s.sarvam_tts_voice_en


async def run_pipecat_superfone_call(
    *,
    websocket: WebSocket,
    call_uuid: str,
    request_uuid: str = "",
    existing_call_id: str = "",
    from_phone: str,
    to_phone: str,
    direction: str = "inbound",
) -> None:
    """Run a live bidirectional Superfone SFVoPI audio session through Pipecat + Sarvam + AgentEngine."""
    settings = get_settings()
    if not settings.sarvam_api_key:
        raise RuntimeError("SARVAM_API_KEY is required for live voice calls.")

    # Imported lazily so Phase 1-3 backend and tests run cleanly without heavy audio deps.
    from pipecat.audio.vad.silero import SileroVADAnalyzer  # type: ignore[import-not-found]
    from pipecat.frames.frames import (  # type: ignore[import-not-found]
        EndFrame,
        InputAudioRawFrame,
        OutputAudioRawFrame,
        TextFrame,
        TranscriptionFrame,
    )
    try:
        from pipecat.frames.frames import InterruptionFrame  # type: ignore[import-not-found]
    except ImportError:
        InterruptionFrame = ()  # type: ignore[assignment,misc]
    from pipecat.pipeline.pipeline import Pipeline  # type: ignore[import-not-found]
    from pipecat.pipeline.runner import PipelineRunner  # type: ignore[import-not-found]
    from pipecat.pipeline.task import PipelineParams, PipelineTask  # type: ignore[import-not-found]
    from pipecat.processors.audio.vad_processor import VADProcessor  # type: ignore[import-not-found]
    from pipecat.processors.frame_processor import FrameDirection, FrameProcessor  # type: ignore[import-not-found]
    from pipecat.serializers.base_serializer import FrameSerializer  # type: ignore[import-not-found]
    from pipecat.services.sarvam.stt import SarvamRealtimeSTTService  # type: ignore[import-not-found]
    from pipecat.services.sarvam.tts import SarvamTTSService  # type: ignore[import-not-found]
    from pipecat.transports.websocket.fastapi import (  # type: ignore[import-not-found]
        FastAPIWebsocketParams,
        FastAPIWebsocketTransport,
    )
    from pipecat.turns.user_turn_processor import UserTurnProcessor  # type: ignore[import-not-found]
    from pipecat.turns.user_turn_strategies import ExternalUserTurnStrategies  # type: ignore[import-not-found]

    class SuperfoneFrameSerializer(FrameSerializer):
        """Translates SFVoPI L16 JSON WebSocket messages to/from Pipecat frames."""

        async def serialize(self, frame) -> str | bytes | None:
            if isinstance(frame, OutputAudioRawFrame):
                return encode_play_audio(frame.audio, sample_rate=8000)
            if InterruptionFrame and isinstance(frame, InterruptionFrame):
                return encode_clear_audio()
            if isinstance(frame, EndFrame):
                return encode_hangup()
            return None

        async def deserialize(self, data: str | bytes):
            if isinstance(data, bytes):
                raw_text = data.decode("utf-8", errors="ignore")
            else:
                raw_text = data
            event_name, event_data = decode_sfvopi_event(raw_text)
            if event_name == "media":
                audio = decode_media_payload(event_data)
                if audio:
                    media = event_data.get("media") or {}
                    sample_rate = int(media.get("sampleRate") or 8000)
                    return InputAudioRawFrame(audio=audio, sample_rate=sample_rate, num_channels=1)
            return None

    t_start = time.monotonic()
    customer_phone = from_phone if direction == "inbound" else to_phone
    business_phone = to_phone if direction == "inbound" else from_phone

    parsed_call_id: uuid.UUID | None = None
    if existing_call_id:
        try:
            parsed_call_id = uuid.UUID(existing_call_id)
        except ValueError:
            parsed_call_id = None

    async with AsyncSessionLocal() as db:
        session, greeting, _lead = await agent_engine.start_session(
            db,
            phone=customer_phone,
            provider="superfone",
            provider_call_uuid=call_uuid,
            request_uuid=request_uuid or None,
            existing_call_id=parsed_call_id,
            to_phone=business_phone,
            direction=direction,
        )
    logger.info(
        "superfone_call_session_ready call_uuid=%s elapsed_ms=%.0f",
        call_uuid,
        (time.monotonic() - t_start) * 1000,
    )

    class AgentEngineProcessor(FrameProcessor):
        """Adapts Pipecat TranscriptionFrames to our shared AgentEngine."""

        def __init__(self, session_id: str) -> None:
            super().__init__()
            self._session_id = session_id
            self._turn_lock = asyncio.Lock()

        async def _run_turn(self, text: str):
            async with self._turn_lock:
                async with AsyncSessionLocal() as db:
                    return await agent_engine.handle_message(db, self._session_id, text)

        async def process_frame(self, frame, direction: FrameDirection):
            await super().process_frame(frame, direction)
            if isinstance(frame, TranscriptionFrame) and frame.text.strip():
                t_turn = time.monotonic()
                logger.info(
                    "superfone_stt_final call_uuid=%s chars=%d",
                    call_uuid,
                    len(frame.text.strip()),
                )
                result = await asyncio.shield(self._run_turn(frame.text.strip()))
                logger.info(
                    "superfone_turn_latency call_uuid=%s agent_ms=%.0f reply_chars=%d",
                    call_uuid,
                    (time.monotonic() - t_turn) * 1000,
                    len(result.reply or ""),
                )
                await self.push_frame(TextFrame(result.reply))
                if result.handover_triggered:
                    await websocket.send_text(
                        encode_transfer(
                            settings.human_handover_phone,
                            reason="Caller requested human agent",
                        )
                    )
                    await self.push_frame(EndFrame())
                return
            await self.push_frame(frame, direction)

    ws_params = FastAPIWebsocketParams(
        audio_in_enabled=True,
        audio_out_enabled=True,
        audio_in_sample_rate=8000,
        audio_out_sample_rate=8000,
        add_wav_header=False,
        serializer=SuperfoneFrameSerializer(),
    )
    transport = FastAPIWebsocketTransport(websocket=websocket, params=ws_params)
    stt = SarvamRealtimeSTTService(
        api_key=settings.sarvam_api_key or os.getenv("SARVAM_API_KEY", ""),
        settings=SarvamRealtimeSTTService.Settings(
            model=settings.sarvam_stt_model,
            language=None,
            stream_type="fast",
        ),
    )
    tts = SarvamTTSService(
        api_key=settings.sarvam_api_key or os.getenv("SARVAM_API_KEY", ""),
        settings=SarvamTTSService.Settings(
            model=settings.sarvam_tts_model,
            voice=_voice_for_language(session.language),
            language=session.language,
            min_buffer_size=30,
        ),
    )
    vad = VADProcessor(vad_analyzer=SileroVADAnalyzer())
    turns = UserTurnProcessor(user_turn_strategies=ExternalUserTurnStrategies())
    agent_proc = AgentEngineProcessor(session.session_id)

    pipeline = Pipeline([transport.input(), vad, stt, turns, agent_proc, tts, transport.output()])
    task = PipelineTask(
        pipeline,
        params=PipelineParams(
            audio_in_sample_rate=8000,
            audio_out_sample_rate=8000,
        ),
    )
    await task.queue_frames([TextFrame(greeting)])

    runner = PipelineRunner(handle_sigint=False)
    try:
        await runner.run(task)
    finally:
        async with AsyncSessionLocal() as db:
            await agent_engine.end_session(db, session.session_id)
