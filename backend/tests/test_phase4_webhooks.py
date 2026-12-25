from __future__ import annotations

import plivo.utils.signature_v3 as plivo_sig_v3
import pytest
from httpx import AsyncClient

from app.core.logging import redact_pii
from tests.conftest import login_headers


def _plivo_sig(method: str, url: str, nonce: str, auth_token: str, params: dict) -> str:
    base_url = (
        plivo_sig_v3.construct_get_url(url, params).decode("utf-8")
        if method == "GET"
        else plivo_sig_v3.construct_post_url(url, params).decode("utf-8")
    )
    return plivo_sig_v3.get_signature_v3(auth_token.encode("utf-8"), base_url, nonce.encode("utf-8")).decode("utf-8")


@pytest.mark.asyncio
async def test_plivo_webhook_signature_and_missed_call_idempotency(client: AsyncClient):
    url = "https://example.test/webhooks/plivo/answer"
    params = {"CallUUID": "plivo-uuid-123", "From": "+919876599999", "To": "+918000000000"}
    nonce = "abc123nonce"
    auth_token = "test_plivo_token_12345"

    # Missing/invalid signature -> 403
    bad = await client.post("/webhooks/plivo/answer", data=params)
    assert bad.status_code == 403

    tampered = await client.post(
        "/webhooks/plivo/answer",
        data=params,
        headers={"X-Plivo-Signature-V3": "invalid", "X-Plivo-Signature-V3-Nonce": nonce},
    )
    assert tampered.status_code == 403

    # Valid V3 signature -> 200 XML <Stream>
    sig = _plivo_sig("POST", url, nonce, auth_token, params)
    ok = await client.post(
        "/webhooks/plivo/answer",
        data=params,
        headers={"X-Plivo-Signature-V3": sig, "X-Plivo-Signature-V3-Nonce": nonce},
    )
    assert ok.status_code == 200
    assert "application/xml" in ok.headers["content-type"]
    assert "<Stream" in ok.text
    assert "wss://example.test/webhooks/plivo/ws" in ok.text

    # Missed call hangup webhook is idempotent
    hang_url = "https://example.test/webhooks/plivo/hangup"
    hang_params = {
        "CallUUID": "missed-uuid-999",
        "From": "+919876588888",
        "To": "+918000000000",
        "CallStatus": "no-answer",
        "Duration": "0",
    }
    h_sig = _plivo_sig("POST", hang_url, nonce, auth_token, hang_params)
    headers = {"X-Plivo-Signature-V3": h_sig, "X-Plivo-Signature-V3-Nonce": nonce}
    assert (await client.post("/webhooks/plivo/hangup", data=hang_params, headers=headers)).status_code == 200
    assert (await client.post("/webhooks/plivo/hangup", data=hang_params, headers=headers)).status_code == 200

    admin_h = await login_headers(client, "admin@test.com", "AdminPass!123")
    calls = (await client.get("/api/calls", headers=admin_h, params={"missed_or_failed": True})).json()
    assert len(calls) == 1
    assert calls[0]["status"] == "missed"


def test_pii_redaction_in_logs():
    raw = "Caller +919876543210 email priya.reddy@gmail.com"
    masked = redact_pii(raw)
    assert "9876543210" not in masked
    assert "3210" in masked
    assert "priya.reddy@gmail.com" not in masked
    assert "p***@gmail.com" in masked


@pytest.mark.asyncio
async def test_outbound_call_consent_dedup_and_webhook(client: AsyncClient):
    h = await login_headers(client, "admin@test.com", "AdminPass!123")
    lead = (await client.post("/api/leads", headers=h, json={"phone": "9876577777", "name": "Vikram"})).json()

    # 1. Without consent -> 403 Forbidden
    no_consent = await client.post("/api/calls/outbound", headers=h, json={"lead_id": lead["id"]})
    assert no_consent.status_code == 403

    # 2. With consent -> 201 Created, direction=outbound, mock provider
    ok = await client.post(
        "/api/calls/outbound",
        headers=h,
        json={"lead_id": lead["id"], "consent_confirmed": True, "reason": "Appointment reminder"},
    )
    assert ok.status_code == 201, ok.text
    call_data = ok.json()
    assert call_data["direction"] == "outbound"
    assert call_data["to_phone"] == "+919876577777"
    assert call_data["status"] == "in_progress"

    # 3. Duplicate active call -> 409 Conflict
    dup = await client.post("/api/calls/outbound", headers=h, json={"lead_id": lead["id"]})
    assert dup.status_code == 409

    # 4. Outbound answer webhook returns <Stream> with direction=outbound
    url = "https://example.test/webhooks/plivo/outbound-answer"
    params = {"CallUUID": call_data["provider_call_uuid"], "From": "+918000000000", "To": "+919876577777"}
    nonce = "outnonce1"
    sig = _plivo_sig("POST", url, nonce, "test_plivo_token_12345", params)
    ans = await client.post(
        "/webhooks/plivo/outbound-answer",
        data=params,
        headers={"X-Plivo-Signature-V3": sig, "X-Plivo-Signature-V3-Nonce": nonce},
    )
    assert ans.status_code == 200
    assert "direction=outbound" in ans.text
