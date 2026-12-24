import os
import tempfile
from collections.abc import AsyncIterator
from pathlib import Path

os.environ.update(
    {
        "APP_ENV": "test",
        "APP_SECRET_KEY": "test-secret-key-that-is-at-least-32-characters",
        "DATABASE_URL": "sqlite+aiosqlite://",
        "COOKIE_SECURE": "false",
        "CORS_ORIGINS": '["http://testserver"]',
        # Existing stream tests exercise the direct proxy path; cache tests opt
        # in explicitly. Never let a test touch the real cache on disk.
        "MEDIA_CACHE_ENABLED": "false",
        "MEDIA_CACHE_DIR": str(Path(tempfile.gettempdir()) / "cloudway-test-media-cache"),
    }
)

import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool, StaticPool

from app.db.base import Base
from app.db.session import get_db
from app.main import app

engine = create_async_engine(
    "sqlite+aiosqlite://",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
SessionFactory = async_sessionmaker(engine, expire_on_commit=False)
POSTGRES_TEST_URL = os.environ.get("CLOUDWAY_TEST_POSTGRES_URL")


async def override_db() -> AsyncIterator[AsyncSession]:
    async with SessionFactory() as session:
        yield session


app.dependency_overrides[get_db] = override_db


@pytest_asyncio.fixture(autouse=True)
async def isolated_process_state() -> AsyncIterator[None]:
    # Module-level state outlives a test, and each test gets its own event loop:
    # a probe task left from an earlier test belongs to a dead loop, and rate
    # limiter hits would throttle later tests that register the same users.
    from app.api.v1 import files as files_api
    from app.services import rate_limit

    rate_limit.reset_all()
    files_api._probe_tasks.clear()
    files_api._probe_in_flight.clear()
    files_api._syncs_running.clear()
    yield
    for task in list(files_api._probe_tasks):
        task.cancel()
    files_api._probe_tasks.clear()
    files_api._probe_in_flight.clear()


@pytest_asyncio.fixture(autouse=True)
async def database() -> AsyncIterator[None]:
    if POSTGRES_TEST_URL:
        # CI migrates the dedicated database with Alembic. Each request can
        # commit its own savepoint without committing the outer test transaction.
        pg = create_async_engine(POSTGRES_TEST_URL, poolclass=NullPool)
        if pg.dialect.name != "postgresql" or pg.url.database != "cloudway_test":
            raise RuntimeError("Use a dedicated PostgreSQL database named cloudway_test")
        async with pg.connect() as connection:
            transaction = await connection.begin()
            SessionFactory.configure(bind=connection, join_transaction_mode="create_savepoint")
            try:
                yield
            finally:
                SessionFactory.configure(bind=engine, join_transaction_mode="conditional_savepoint")
                await transaction.rollback()
        return
    async with engine.begin() as connection:
        await connection.exec_driver_sql("PRAGMA foreign_keys=ON")
        await connection.run_sync(Base.metadata.create_all)
    yield
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.drop_all)


@pytest_asyncio.fixture
async def client() -> AsyncIterator[AsyncClient]:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as value:
        yield value
