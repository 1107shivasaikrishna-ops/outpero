from __future__ import annotations

from collections.abc import AsyncGenerator

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import get_settings

_settings = get_settings()

_db_url = _settings.async_database_url
_is_sqlite = _db_url.startswith("sqlite")

_engine_kwargs: dict[str, object] = {
    "echo": False,
    "pool_pre_ping": True,
    "future": True,
    "connect_args": _settings.db_connect_args,
}
if not _is_sqlite:
    _engine_kwargs.update({"pool_size": 5, "max_overflow": 10, "pool_recycle": 300})

engine = create_async_engine(_db_url, **_engine_kwargs)

AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autoflush=False,
)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async with AsyncSessionLocal() as session:
        yield session
