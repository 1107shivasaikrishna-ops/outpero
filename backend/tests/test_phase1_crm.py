from __future__ import annotations

import pytest
from httpx import AsyncClient

from tests.conftest import login_headers


@pytest.mark.asyncio
async def test_auth_and_rbac(client: AsyncClient):
    # Unauthenticated access rejected
    assert (await client.get("/api/leads")).status_code == 401

    # Wrong password rejected
    bad = await client.post("/api/auth/login", json={"email": "admin@test.com", "password": "wrongpassword"})
    assert bad.status_code == 401

    # Staff cannot create admin-only resources
    staff_h = await login_headers(client, "staff@test.com", "StaffPass!123")
    denied = await client.post(
        "/api/services",
        headers=staff_h,
        json={"code": "x_ray", "name": "X-Ray", "duration_minutes": 20},
    )
    assert denied.status_code == 403

    # Admin can create service
    admin_h = await login_headers(client, "admin@test.com", "AdminPass!123")
    created = await client.post(
        "/api/services",
        headers=admin_h,
        json={"code": "x_ray", "name": "X-Ray", "duration_minutes": 20, "price_inr": 500},
    )
    assert created.status_code == 201
    assert created.json()["price_inr"] == 500.0


@pytest.mark.asyncio
async def test_leads_stage_history_calls_and_dpdp_erasure(client: AsyncClient):
    admin_h = await login_headers(client, "admin@test.com", "AdminPass!123")

    # Phone normalization (10-digit Indian -> +91)
    r = await client.post(
        "/api/leads",
        headers=admin_h,
        json={
            "phone": "9876543210",
            "name": "Priya Reddy",
            "email": "priya@example.com",
            "preferred_language": "te-IN",
            "requirement": "General Consultation",
        },
    )
    assert r.status_code == 201
    lead = r.json()
    assert lead["phone_e164"] == "+919876543210"
    assert lead["stage"] == "new"

    # Duplicate phone blocked
    dup = await client.post("/api/leads", headers=admin_h, json={"phone": "+919876543210"})
    assert dup.status_code == 409

    # Lookup works with alternate format
    found = await client.get("/api/leads/lookup", headers=admin_h, params={"phone": "09876543210"})
    assert found.status_code == 200
    assert found.json()["id"] == lead["id"]

    # Stage transition appends audit history
    st = await client.post(
        f"/api/leads/{lead['id']}/stage",
        headers=admin_h,
        json={"to_stage": "qualified", "reason": "Confirmed budget"},
    )
    assert st.status_code == 200
    assert st.json()["stage"] == "qualified"

    # Create call & ordered transcripts
    call_r = await client.post(
        "/api/calls",
        headers=admin_h,
        json={"from_phone": "9876543210", "to_phone": "+918000000000", "provider_call_uuid": "uuid-1"},
    )
    assert call_r.status_code == 201
    call_id = call_r.json()["id"]

    t1 = await client.post(
        f"/api/calls/{call_id}/transcripts",
        headers=admin_h,
        json={"speaker": "agent", "text": "Hello!", "language": "en-IN", "latency_ms": 120},
    )
    t2 = await client.post(
        f"/api/calls/{call_id}/transcripts",
        headers=admin_h,
        json={"speaker": "caller", "text": "Need consultation", "language": "en-IN"},
    )
    assert t1.json()["seq"] == 1
    assert t2.json()["seq"] == 2

    # Pipeline board counts reflect our lead
    pipe = await client.get("/api/dashboard/pipeline", headers=admin_h)
    assert pipe.status_code == 200
    assert pipe.json()["total_leads"] == 1
    assert pipe.json()["calls_today"] == 1

    # Detail includes stage_history
    detail = await client.get(f"/api/leads/{lead['id']}", headers=admin_h)
    assert detail.status_code == 200
    assert len(detail.json()["stage_history"]) == 2

    # DPDP right-to-erasure anonymizes caller PII
    erased = await client.delete(f"/api/leads/{lead['id']}/erase", headers=admin_h)
    assert erased.status_code == 200
    assert erased.json()["name"] == "[Erased]"
    assert erased.json()["email"] is None
    assert erased.json()["erased_at"] is not None

    call_after = await client.get(f"/api/calls/{call_id}", headers=admin_h)
    assert call_after.json()["transcripts"][1]["text"] == "[Erased]"
