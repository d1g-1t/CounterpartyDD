import asyncio
from uuid import uuid4

import pytest
from alembic import command
from httpx import AsyncClient
from redis.asyncio import Redis
from sqlalchemy import text

from counterparty_dd.application.audit import AuditLog
from counterparty_dd.domain.enums import UserRole
from counterparty_dd.infrastructure.container import Container
from counterparty_dd.infrastructure.db.models import AlertModel
from counterparty_dd.infrastructure.throttle import RedisLoginThrottle
from counterparty_dd.infrastructure.worker import run_monitoring_scan
from tests.conftest import Clock, Tenant
from tests.flow import API, Headers, call, full_flow
from tests.integration.conftest import alembic_config

pytestmark = pytest.mark.integration


async def test_migrations_match_models_and_downgrade(migrated: str) -> None:
    config = alembic_config(migrated)
    await asyncio.to_thread(command.check, config)
    await asyncio.to_thread(command.downgrade, config, "base")
    await asyncio.to_thread(command.upgrade, config, "head")


async def test_full_flow_on_postgres(pg_client: AsyncClient, pg_headers: Headers, pg_container: Container) -> None:
    result = await full_flow(pg_client, pg_headers)
    assert (await pg_client.get(f"{API}/health/ready")).json() == {"status": "ok", "database": "ok", "redis": "ok"}
    async with pg_container.engine.connect() as conn:
        kinds = await conn.scalar(
            text(
                "SELECT data_type FROM information_schema.columns WHERE table_name = :t AND column_name = 'explanation'"
            ),
            {"t": AlertModel.__tablename__},
        )
    assert kinds == "jsonb"
    pg_container.clock.advance(days=31)  # type: ignore[attr-defined]
    assert await run_monitoring_scan(pg_container) == 1
    case = await call(pg_client, "GET", f"/cases/{result['case_id']}", pg_headers[UserRole.ANALYST], 200)
    assert case["status"] == "MONITORED"


async def test_audit_chain_is_serialized_under_concurrency(pg_container: Container, clock: Clock) -> None:
    tenant_id, resource = uuid4(), uuid4()
    secret = pg_container.settings.audit_secret.get_secret_value()

    async def append(index: int) -> None:
        async with pg_container.session_factory() as session:
            await AuditLog(session, secret, clock).append(tenant_id, None, "case", resource, "TEST", {"i": index})
            await session.commit()

    await asyncio.gather(*(append(i) for i in range(20)))
    async with pg_container.session_factory() as session:
        log = AuditLog(session, secret, clock)
        check = await log.verify(tenant_id)
        assert check.valid
        assert check.events == 20
        assert [e.seq for e in await log.timeline(tenant_id, resource)] == list(range(1, 21))
        await session.execute(
            text("UPDATE audit_events SET payload = CAST(:p AS JSONB) WHERE tenant_id = :t AND seq = 7"),
            {"p": '{"i": 999}', "t": tenant_id},
        )
        await session.commit()
        broken = await log.verify(tenant_id)
        assert not broken.valid
        assert broken.broken_at == 7


async def test_redis_login_throttle(redis: Redis, pg_client: AsyncClient, pg_tenant: Tenant) -> None:
    throttle = RedisLoginThrottle(redis, attempts=2, window_seconds=60)
    await throttle.failed("k")
    assert not await throttle.blocked("k")
    await throttle.failed("k")
    assert await throttle.blocked("k")
    assert 0 < await redis.ttl("cdd:login:k") <= 60
    await throttle.reset("k")
    assert not await throttle.blocked("k")
    email = pg_tenant.users[UserRole.AUDITOR].email
    for _ in range(5):
        await pg_client.post(f"{API}/auth/login", json={"email": email, "password": "wrong"})
    response = await pg_client.post(f"{API}/auth/login", json={"email": email, "password": "demo-password-2026"})
    assert response.status_code == 429
