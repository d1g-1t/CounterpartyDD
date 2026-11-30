import os
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from httpx import ASGITransport, AsyncClient
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from counterparty_dd.api.app import create_app
from counterparty_dd.infrastructure.container import Container, build_container
from tests.conftest import Clock, Tenant, create_tenant, login, make_settings

PG_URL = os.environ.get("CDD_TEST_DATABASE_URL")
REDIS_URL = os.environ.get("CDD_TEST_REDIS_URL")
ROOT = Path(__file__).resolve().parents[2]

pytestmark = pytest.mark.integration


def alembic_config(url: str) -> Config:
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "migrations"))
    config.set_main_option("sqlalchemy.url", url)
    return config


async def reset_schema(url: str) -> None:
    engine = create_async_engine(url)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
    await engine.dispose()


@pytest.fixture
def pg_url() -> str:
    if not PG_URL or not REDIS_URL:
        pytest.skip("CDD_TEST_DATABASE_URL и CDD_TEST_REDIS_URL не заданы")
    return PG_URL


@pytest.fixture
async def migrated(pg_url: str) -> str:
    await reset_schema(pg_url)
    await __import__("asyncio").to_thread(command.upgrade, alembic_config(pg_url), "head")
    return pg_url


@pytest.fixture
async def redis(pg_url: str) -> AsyncIterator[Redis]:
    client = Redis.from_url(REDIS_URL or "")
    await client.flushdb()
    yield client
    await client.flushdb()
    await client.aclose()


@pytest.fixture
async def pg_container(migrated: str, redis: Redis, clock: Clock) -> AsyncIterator[Container]:
    built = build_container(make_settings(migrated, redis_url=REDIS_URL), clock)
    yield built
    await built.close()


@pytest.fixture
async def pg_tenant(pg_container: Container) -> Tenant:
    return await create_tenant(pg_container)


@pytest.fixture
async def pg_client(pg_container: Container) -> AsyncIterator[AsyncClient]:
    app = create_app(pg_container)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        yield http


@pytest.fixture
async def pg_headers(pg_client: AsyncClient, pg_tenant: Tenant) -> dict:  # type: ignore[type-arg]
    return {role: await login(pg_client, user.email) for role, user in pg_tenant.users.items()}
