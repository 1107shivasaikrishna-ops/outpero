from __future__ import annotations

import os
import sys
from collections.abc import AsyncGenerator
from pathlib import Path

import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

# Ensure backend/ is importable and configure isolated test env BEFORE importing app
BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

os.environ["ENVIRONMENT"] = "test"
os.environ["SECRET_KEY"] = "test-secret-key-at-least-32-chars-long-0000"
os.environ["DATABASE_URL"] = "sqlite+aiosqlite:///:memory:"
os.environ["GOOGLE_CALENDAR_PROVIDER"] = "mock"
os.environ["EMAIL_PROVIDER"] = "mock"
os.environ["PLIVO_AUTH_TOKEN"] = "test_plivo_token_12345"
os.environ["PLIVO_AUTH_ID"] = "MA_TEST_ID"
os.environ["PUBLIC_BASE_URL"] = "https://example.test"
os.environ["VERIFY_PLIVO_WEBHOOKS"] = "true"
os.environ["LLM_API_KEY"] = ""
os.environ["SARVAM_API_KEY"] = ""
os.environ["GROQ_API_KEY"] = ""
os.environ["BUSINESS_NAME"] = "Sunrise Clinic"
os.environ["HUMAN_HANDOVER_PHONE"] = "+919999888877"

from app.core.config import get_settings  # noqa: E402

get_settings.cache_clear()

from app.core.security import hash_password, reset_login_rate_limit, reset_public_rate_limit  # noqa: E402
from app.db.models import Base, Service, User, UserRole  # noqa: E402
from app.db.session import get_db  # noqa: E402
from app.main import app  # noqa: E402
from app.services.calendar_service import get_mock_calendar  # noqa: E402
from app.services.email_service import get_mock_email  # noqa: E402


@pytest_asyncio.fixture()
async def db_session() -> AsyncGenerator[AsyncSession, None]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", future=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    async with session_factory() as session:
        # Reset mock singletons & login limiter per test
        cal = get_mock_calendar()
        cal.events.clear()
        cal.external_busy.clear()
        cal.fail_next_create = None
        cal.fail_next_freebusy = None
        cal.create_call_count = 0

        mail = get_mock_email()
        mail.sent.clear()
        mail.fail_next_send = None
        mail.send_call_count = 0
        reset_login_rate_limit()
        reset_public_rate_limit()

        # Seed admin, staff, and sample service (price_inr=None -> never invent price)
        admin = User(
            email="admin@test.com",
            password_hash=hash_password("AdminPass!123"),
            full_name="Test Admin",
            role=UserRole.admin,
        )
        staff = User(
            email="staff@test.com",
            password_hash=hash_password("StaffPass!123"),
            full_name="Test Staff",
            role=UserRole.staff,
        )
        svc = Service(
            code="consultation",
            name="General Consultation",
            description="30-minute consultation",
            duration_minutes=30,
            price_inr=None,
            is_active=True,
        )
        session.add_all([admin, staff, svc])
        await session.commit()
        yield session

    await engine.dispose()


@pytest_asyncio.fixture()
async def client(db_session: AsyncSession) -> AsyncGenerator[AsyncClient, None]:
    async def _override_get_db() -> AsyncGenerator[AsyncSession, None]:
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as ac:
        yield ac
    app.dependency_overrides.clear()


async def login_headers(client: AsyncClient, email: str, password: str) -> dict[str, str]:
    resp = await client.post("/api/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200, resp.text
    token = resp.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}
