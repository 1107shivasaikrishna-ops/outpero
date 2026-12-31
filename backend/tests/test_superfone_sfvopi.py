from __future__ import annotations

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.db.models import Call, CallStatus
from app.services.telephony_service import (
    SuperfoneTelephonyProvider,
    TelephonyError,
    get_telephony_provider,
)


@pytest.mark.asyncio
async def test_superfone_provider_selection_and_validation():
    s_missing = Settings(telephony_provider="superfone", superfone_api_key="", superfone_from_number="")
    p = get_telephony_provider(s_missing)
    assert isinstance(p, SuperfoneTelephonyProvider)

    with pytest.raises(TelephonyError, match="SUPERFONE_API_KEY"):
        await p.initiate_outbound_call(
            to_phone="+919876543210",
            from_phone="+918000000003",
            answer_url="https://example.test/webhooks/superfone/outbound-answer",
            hangup_url="https://example.test/webhooks/superfone/hangup",
        )

    s_no_from = Settings(
        telephony_provider="superfone",
        superfone_api_key="sf_test_key",
        superfone_from_number="",
    )
    with pytest.raises(TelephonyError, match="SUPERFONE_FROM_NUMBER"):
        await get_telephony_provider(s_no_from).initiate_outbound_call(
            to_phone="+919876543210",
            from_phone="",
            answer_url="https://example.test/webhooks/superfone/outbound-answer",
            hangup_url="https://example.test/webhooks/superfone/hangup",
        )


@pytest.mark.asyncio
async def test_superfone_answer_and_hangup_webhooks_verify_secret(
    client: AsyncClient, db_session: AsyncSession, monkeypatch
):
    monkeypatch.setenv("SUPERFONE_WEBHOOK_SECRET", "sf_secret_123")
    monkeypatch.setenv("VERIFY_SUPERFONE_WEBHOOKS", "true")
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://example.test")
    from app.core.config import get_settings

    get_settings.cache_clear()

    try:
        answer_payload = {
            "call_uuid": "sf-call-001",
            "from": "+919876511111",
            "to": "+918000000003",
            "direction": "INBOUND",
            "call_status": "IN_PROGRESS",
        }
        # Missing/wrong secret -> 403
        bad = await client.post("/webhooks/superfone/answer", json=answer_payload)
        assert bad.status_code == 403

        wrong = await client.post(
            "/webhooks/superfone/answer",
            json=answer_payload,
            headers={"Authorization": "Bearer wrong-secret"},
        )
        assert wrong.status_code == 403

        # Valid query token param also accepted (for SFVoPI POST /sfvopi/apps URLs)
        ok_qs = await client.post(
            "/webhooks/superfone/answer?token=sf_secret_123",
            json=answer_payload,
        )
        assert ok_qs.status_code == 200, ok_qs.text

        # Valid Bearer secret -> 200 SFVoPI stream JSON
        ok = await client.post(
            "/webhooks/superfone/answer",
            json=answer_payload,
            headers={"Authorization": "Bearer sf_secret_123"},
        )
        assert ok.status_code == 200, ok.text
        stream = ok.json()["stream"]
        assert stream["url"].startswith("wss://example.test/webhooks/superfone/ws?")
        assert stream["codec"] == "L16"
        assert stream["sample_rate"] == 8000
        assert stream["direction"] == "BOTH"

        # Hangup with NO_ANSWER creates missed call idempotently
        hangup_payload = {
            "call_uuid": "sf-call-001",
            "from": "+919876511111",
            "to": "+918000000003",
            "direction": "INBOUND",
            "call_status": "NO_ANSWER",
            "duration": 0,
        }
        h1 = await client.post(
            "/webhooks/superfone/hangup",
            json=hangup_payload,
            headers={"X-Webhook-Secret": "sf_secret_123"},
        )
        assert h1.status_code == 200
        h2 = await client.post(
            "/webhooks/superfone/hangup",
            json=hangup_payload,
            headers={"X-Webhook-Secret": "sf_secret_123"},
        )
        assert h2.status_code == 200

        calls = (
            await db_session.execute(select(Call).where(Call.provider_call_uuid == "sf-call-001"))
        ).scalars().all()
        assert len(calls) == 1
        assert calls[0].provider == "superfone"
        assert calls[0].status == CallStatus.missed
    finally:
        get_settings.cache_clear()


def test_superfone_audio_frame_helpers_roundtrip():
    import json

    from app.voice.superfone_serializer import (
        decode_media_payload,
        decode_sfvopi_event,
        encode_hangup,
        encode_play_audio,
        encode_transfer,
    )

    pcm = b"\x00\x01\x02\x03" * 80  # 320 bytes = 20ms @ 8kHz L16
    raw_msg = encode_play_audio(pcm, sample_rate=8000)
    event_name, event_data = decode_sfvopi_event(raw_msg)
    assert event_name == "playAudio"
    assert event_data["media"]["contentType"] == "audio/x-l16"
    assert event_data["media"]["sampleRate"] == 8000
    assert decode_media_payload(event_data) == pcm

    assert json.loads(encode_hangup()) == {"event": "hangup"}
    tx = json.loads(encode_transfer("+919876543210"))
    assert tx["event"] == "transfer"
    assert tx["to"] == "+919876543210"

