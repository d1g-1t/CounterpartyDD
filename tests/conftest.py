import os
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest

os.environ.setdefault("CDD_TOKEN_SECRET", "test-token-secret-0123456789abcdef-xyz")
os.environ.setdefault("CDD_AUDIT_SECRET", "test-audit-secret-0123456789abcdef-xyz")
from httpx import ASGITransport, AsyncClient

from counterparty_dd.api.app import create_app
from counterparty_dd.core.config import Settings
from counterparty_dd.core.security import hash_password
from counterparty_dd.domain.enums import UserRole
from counterparty_dd.infrastructure.container import Container
from counterparty_dd.infrastructure.db.models import Base, UserModel
from counterparty_dd.infrastructure.db.session import build_engine, build_session_factory
from counterparty_dd.infrastructure.throttle import MemoryLoginThrottle

PASSWORD = "demo-password-2026"
PASSWORD_HASH = hash_password(PASSWORD)


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 10, 16, 9, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kwargs: float) -> None:
        self.now += timedelta(**kwargs)


def make_settings(database_url: str, **overrides: object) -> Settings:
    values: dict[str, object] = {
        "database_url": database_url,
        "redis_url": os.environ.get("CDD_TEST_REDIS_URL", "redis://localhost:6399/15"),
        "token_secret": "test-token-secret-0123456789abcdef-xyz",
        "audit_secret": "test-audit-secret-0123456789abcdef-xyz",
        "high_risk_countries": ["XX"],
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)  # type: ignore[arg-type]


def build_test_container(settings: Settings, clock: Clock) -> Container:
    engine = build_engine(settings.database_url)
    return Container(
        settings=settings,
        engine=engine,
        session_factory=build_session_factory(engine),
        throttle=MemoryLoginThrottle(settings.login_attempts),
        clock=clock,
    )


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
async def container(tmp_path: Path, clock: Clock) -> AsyncIterator[Container]:
    built = build_test_container(make_settings(f"sqlite+aiosqlite:///{tmp_path / 'cdd.db'}"), clock)
    async with built.engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield built
    await built.close()


class Tenant:
    def __init__(self, tenant_id: UUID, users: dict[UserRole, UserModel]) -> None:
        self.id = tenant_id
        self.users = users


async def create_tenant(container: Container, prefix: str = "") -> Tenant:
    tenant_id = uuid4()
    users: dict[UserRole, UserModel] = {}
    async with container.session_factory() as session:
        for role in UserRole:
            user = UserModel(
                tenant_id=tenant_id,
                email=f"{prefix}{role.value.lower()}@demo-cdd.ru",
                full_name=f"{role.value} demo",
                role=role.value,
                hashed_password=PASSWORD_HASH,
                created_at=container.clock(),
            )
            session.add(user)
            users[role] = user
        await session.commit()
    return Tenant(tenant_id, users)


@pytest.fixture
async def tenant(container: Container) -> Tenant:
    return await create_tenant(container)


@pytest.fixture
async def client(container: Container) -> AsyncIterator[AsyncClient]:
    app = create_app(container)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        yield http


async def login(client: AsyncClient, email: str) -> dict[str, str]:
    response = await client.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


@pytest.fixture
async def headers(client: AsyncClient, tenant: Tenant) -> dict[UserRole, dict[str, str]]:
    return {role: await login(client, user.email) for role, user in tenant.users.items()}
