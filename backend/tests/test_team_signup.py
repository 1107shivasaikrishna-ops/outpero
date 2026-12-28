from __future__ import annotations

import pytest
from httpx import AsyncClient

from app.core.security import reset_login_rate_limit, reset_signup_rate_limit


async def _login_headers(client: AsyncClient, email: str, password: str) -> dict[str, str]:
    resp = await client.post("/api/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200, resp.text
    token = resp.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.asyncio
async def test_signup_creates_inactive_staff_and_does_not_login(client: AsyncClient):
    reset_signup_rate_limit()
    resp = await client.post(
        "/api/auth/signup",
        json={
            "full_name": "New Member",
            "email": "NewMember@Test.com",
            "password": "Password123!",
        },
    )
    assert resp.status_code == 201, resp.text
    data = resp.json()
    assert data["email"] == "newmember@test.com"
    assert data["full_name"] == "New Member"
    assert data["role"] == "staff"
    assert data["is_active"] is False
    assert "access_token" not in data
    assert "refresh_token" not in data
    assert "access_token" not in resp.cookies


@pytest.mark.asyncio
async def test_signup_rejects_client_role_or_is_active_and_short_password(client: AsyncClient):
    reset_signup_rate_limit()
    r1 = await client.post(
        "/api/auth/signup",
        json={
            "full_name": "Escalation Attempt",
            "email": "esc1@test.com",
            "password": "Password123!",
            "role": "admin",
        },
    )
    assert r1.status_code == 422

    r2 = await client.post(
        "/api/auth/signup",
        json={
            "full_name": "Active Attempt",
            "email": "esc2@test.com",
            "password": "Password123!",
            "is_active": True,
        },
    )
    assert r2.status_code == 422

    r3 = await client.post(
        "/api/auth/signup",
        json={
            "full_name": "Short Pass",
            "email": "short@test.com",
            "password": "short",
        },
    )
    assert r3.status_code == 422


@pytest.mark.asyncio
async def test_signup_rate_limit_by_ip_across_different_emails(client: AsyncClient):
    reset_signup_rate_limit()
    for i in range(5):
        resp = await client.post(
            "/api/auth/signup",
            json={
                "full_name": f"User {i}",
                "email": f"ratelimit{i}@test.com",
                "password": "Password123!",
            },
        )
        assert resp.status_code == 201, resp.text

    blocked = await client.post(
        "/api/auth/signup",
        json={
            "full_name": "User 5",
            "email": "ratelimit5@test.com",
            "password": "Password123!",
        },
    )
    assert blocked.status_code == 429


@pytest.mark.asyncio
async def test_login_messages_for_inactive_vs_wrong_password(client: AsyncClient):
    reset_signup_rate_limit()
    reset_login_rate_limit()

    signup_resp = await client.post(
        "/api/auth/signup",
        json={
            "full_name": "Pending User",
            "email": "pending@test.com",
            "password": "Password123!",
        },
    )
    assert signup_resp.status_code == 201

    wrong_pw = await client.post(
        "/api/auth/login",
        json={"email": "pending@test.com", "password": "WrongPassword!"},
    )
    assert wrong_pw.status_code == 401
    assert wrong_pw.json()["detail"] == "Invalid email or password"

    correct_pw = await client.post(
        "/api/auth/login",
        json={"email": "pending@test.com", "password": "Password123!"},
    )
    assert correct_pw.status_code == 403
    assert correct_pw.json()["detail"] == "Waiting for admin approval"


@pytest.mark.asyncio
async def test_admin_approval_and_rejection_flow(client: AsyncClient):
    reset_signup_rate_limit()
    reset_login_rate_limit()

    u1 = (
        await client.post(
            "/api/auth/signup",
            json={"full_name": "Approve Me", "email": "approve@test.com", "password": "Password123!"},
        )
    ).json()
    u2 = (
        await client.post(
            "/api/auth/signup",
            json={"full_name": "Reject Me", "email": "reject@test.com", "password": "Password123!"},
        )
    ).json()

    staff_headers = await _login_headers(client, "staff@test.com", "StaffPass!123")
    assert (await client.get("/api/auth/users/pending", headers=staff_headers)).status_code == 403
    assert (
        await client.post(f"/api/auth/users/{u1['id']}/approve", headers=staff_headers)
    ).status_code == 403
    assert (
        await client.delete(f"/api/auth/users/{u2['id']}/reject", headers=staff_headers)
    ).status_code == 403

    admin_headers = await _login_headers(client, "admin@test.com", "AdminPass!123")
    pending = (await client.get("/api/auth/users/pending", headers=admin_headers)).json()
    pending_ids = {p["id"] for p in pending}
    assert u1["id"] in pending_ids
    assert u2["id"] in pending_ids

    # Approve u1 -> can now log in
    approved = await client.post(f"/api/auth/users/{u1['id']}/approve", headers=admin_headers)
    assert approved.status_code == 200
    assert approved.json()["is_active"] is True

    login_u1 = await client.post(
        "/api/auth/login",
        json={"email": "approve@test.com", "password": "Password123!"},
    )
    assert login_u1.status_code == 200

    # Rejecting an active user must be blocked
    reject_active = await client.delete(f"/api/auth/users/{u1['id']}/reject", headers=admin_headers)
    assert reject_active.status_code == 400

    # Rejecting an inactive user deletes it
    reject_inactive = await client.delete(f"/api/auth/users/{u2['id']}/reject", headers=admin_headers)
    assert reject_inactive.status_code == 204

    pending_after = (await client.get("/api/auth/users/pending", headers=admin_headers)).json()
    assert pending_after == []
