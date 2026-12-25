from __future__ import annotations

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.api.agent_lab import _isolated_db
from app.db.models import Service
from tests.conftest import login_headers


@pytest.mark.asyncio
async def test_isolated_db_creates_and_queries_sqlite():
    db, engine = await _isolated_db()
    try:
        services = (await db.execute(select(Service))).scalars().all()
        assert len(services) == 1
        assert services[0].code == "consultation"
    finally:
        await db.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_agent_lab_providers_and_all_scenarios_pass(client: AsyncClient):
    h = await login_headers(client, "admin@test.com", "AdminPass!123")

    providers = (await client.get("/api/agent-lab/providers", headers=h)).json()
    assert len(providers) == 6
    assert any(p["name"] == "Telephony" and p["status"] == "Mock" for p in providers)

    scenarios = (await client.get("/api/agent-lab/scenarios", headers=h)).json()
    assert len(scenarios) == 9

    results = (await client.post("/api/agent-lab/run", headers=h, json={})).json()
    assert len(results) == 9
    for r in results:
        assert r["passed"] is True, f"Scenario {r['id']} failed: {r.get('error')}"
