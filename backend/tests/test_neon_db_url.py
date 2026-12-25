from __future__ import annotations

from app.core.config import parse_async_database_url


def test_parse_neon_postgresql_url_strips_unsupported_kwargs_and_enables_ssl():
    raw = "postgresql://neondb_owner:secret@ep-cool-123.us-east-2.aws.neon.tech/neondb?sslmode=require&channel_binding=require"
    clean_url, connect_args = parse_async_database_url(raw)
    assert clean_url == "postgresql+asyncpg://neondb_owner:secret@ep-cool-123.us-east-2.aws.neon.tech/neondb"
    assert connect_args == {"ssl": "require"}


def test_parse_postgres_scheme_and_local_and_sqlite_urls():
    url_pg, args_pg = parse_async_database_url("postgres://user:pass@db.example.com:5432/outpero?sslmode=require")
    assert url_pg == "postgresql+asyncpg://user:pass@db.example.com:5432/outpero"
    assert args_pg == {"ssl": "require"}

    url_local, args_local = parse_async_database_url("postgresql+asyncpg://aicaller:pass@localhost:5432/aicaller")
    assert url_local == "postgresql+asyncpg://aicaller:pass@localhost:5432/aicaller"
    assert args_local == {}

    url_sq, args_sq = parse_async_database_url("sqlite+aiosqlite:///./aicaller.db")
    assert url_sq == "sqlite+aiosqlite:///./aicaller.db"
    assert args_sq == {"check_same_thread": False}
