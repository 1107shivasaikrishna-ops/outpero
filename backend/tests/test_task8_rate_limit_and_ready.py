from __future__ import annotations

import pytest
from httpx import AsyncClient

from app.core.security import reset_public_rate_limit
from app.main import AsyncSessionLocal


@pytest.mark.asyncio
async def test_public_endpoints_rate_limited_ignoring_spoofed_forwarded_for(client: AsyncClient):
    reset_public_rate_limit()
    # Availability: 30 allowed per real visitor IP; spoofing leftmost XFF cannot bypass,
    # while a second distinct visitor IP still has its own separate bucket.
    for i in range(30):
        r = await client.get(
            "/api/public/availability",
            params={"limit": 1},
            headers={"X-Forwarded-For": f"10.0.0.{i + 1}, 203.0.113.50"},
        )
        assert r.status_code == 200, r.text

    blocked_avail = await client.get(
        "/api/public/availability",
        params={"limit": 1},
        headers={"X-Forwarded-For": "192.0.2.99, 203.0.113.50"},
    )
    assert blocked_avail.status_code == 429

    # Different visitor IP is NOT blocked by 203.0.113.50's limit
    other_visitor = await client.get(
        "/api/public/availability",
        params={"limit": 1},
        headers={"X-Forwarded-For": "203.0.113.51"},
    )
    assert other_visitor.status_code == 200

    # Book: 10 allowed per visitor IP, 11th returns 429 even with spoofed leftmost XFF
    reset_public_rate_limit()
    for i in range(10):
        r = await client.post(
            "/api/public/book",
            json={
                "name": "Rate Test",
                "phone": "+919876508001",
                "email": "rate@example.com",
                "starts_at": "2020-01-01T10:00:00+05:30",
                "consent_confirmed": True,
            },
            headers={"X-Forwarded-For": f"198.51.100.{i + 1}, 203.0.113.60"},
        )
        assert r.status_code in (400, 422)

    blocked_book = await client.post(
        "/api/public/book",
        json={
            "name": "Rate Test",
            "phone": "+919876508001",
            "email": "rate@example.com",
            "starts_at": "2020-01-01T10:00:00+05:30",
            "consent_confirmed": True,
        },
        headers={"X-Forwarded-For": "198.51.100.99, 203.0.113.60"},
    )
    assert blocked_book.status_code == 429


@pytest.mark.asyncio
async def test_ready_does_not_leak_db_exception_details(client: AsyncClient, monkeypatch):
    class _BrokenSession:
        async def __aenter__(self):
            raise RuntimeError("SECRET_DB_PASSWORD_LEAK_123")

        async def __aexit__(self, *args):
            return False

    monkeypatch.setattr("app.main.AsyncSessionLocal", lambda: _BrokenSession())
    resp = await client.get("/ready")
    assert resp.status_code == 503
    assert "SECRET_DB_PASSWORD_LEAK_123" not in resp.text
    assert resp.json().get("status") == "not_ready"
    _ = AsyncSessionLocal
