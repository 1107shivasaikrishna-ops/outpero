from __future__ import annotations

from pathlib import Path

import pytest
from httpx import AsyncClient

from app.core.config import Settings
from app.services.telephony_service import TelephonyError, get_telephony_provider
from tests.conftest import login_headers


@pytest.mark.asyncio
async def test_production_mock_telephony_refuses_pretend_call(client: AsyncClient, monkeypatch):
    prod_settings = Settings(
        environment="production",
        telephony_provider="mock",
        secret_key="prod-secret-key-at-least-32-chars-long-1234",
        admin_password="StrongProdPass!1234",
    )
    with pytest.raises(TelephonyError, match="disabled in production"):
        await get_telephony_provider(prod_settings).initiate_outbound_call(
            to_phone="+919876509001",
            from_phone="+918000000000",
            answer_url="https://example.test/a",
            hangup_url="https://example.test/h",
        )

    monkeypatch.setattr("app.api.calls.get_settings", lambda: prod_settings)
    h = await login_headers(client, "admin@test.com", "AdminPass!123")
    lead = (await client.post("/api/leads", headers=h, json={"phone": "9876509001", "name": "Prod Test"})).json()
    resp = await client.post(
        "/api/calls/outbound",
        headers=h,
        json={"lead_id": lead["id"], "consent_confirmed": True},
    )
    assert resp.status_code == 503
    assert "disabled in production" in resp.json()["detail"]


def test_env_example_deployment_md_and_render_yaml_include_telephony_and_secrets():
    root = Path(__file__).resolve().parents[2]
    env_ex = (root / ".env.example").read_text(encoding="utf-8")
    deploy_md = (root / "DEPLOYMENT.md").read_text(encoding="utf-8")
    render_yaml = (root / "render.yaml").read_text(encoding="utf-8")

    assert "TELEPHONY_PROVIDER=" in env_ex
    assert "TELEPHONY_PROVIDER" in deploy_md
    for key in (
        "TELEPHONY_PROVIDER",
        "PLIVO_AUTH_ID",
        "PLIVO_AUTH_TOKEN",
        "SARVAM_API_KEY",
        "LLM_API_KEY",
        "GOOGLE_SERVICE_ACCOUNT_JSON",
        "RESEND_API_KEY",
    ):
        assert key in render_yaml
