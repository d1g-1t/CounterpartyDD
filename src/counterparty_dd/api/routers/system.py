from fastapi import APIRouter
from fastapi.responses import JSONResponse
from sqlalchemy import text

from counterparty_dd.api.deps import ActorDep, ContainerDep, UowDep
from counterparty_dd.api.schemas import LoginIn, MeOut, RefreshIn, TokensOut
from counterparty_dd.application.auth import AuthService

router = APIRouter()


@router.get("/health", tags=["system"])
async def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/health/ready", tags=["system"])
async def ready(container: ContainerDep) -> JSONResponse:
    checks: dict[str, str] = {}
    try:
        async with container.engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        checks["database"] = "ok"
    except Exception:  # noqa: BLE001
        checks["database"] = "fail"
    if container.redis is not None:
        try:
            await container.redis.ping()
            checks["redis"] = "ok"
        except Exception:  # noqa: BLE001
            checks["redis"] = "fail"
    healthy = all(v == "ok" for v in checks.values())
    return JSONResponse({"status": "ok" if healthy else "degraded", **checks}, status_code=200 if healthy else 503)


@router.post("/auth/login", response_model=TokensOut, tags=["auth"])
async def login(body: LoginIn, uow: UowDep, container: ContainerDep) -> TokensOut:
    pair = await AuthService(uow, container.throttle).login(body.email, body.password)
    return TokensOut(access_token=pair.access_token, refresh_token=pair.refresh_token)


@router.post("/auth/refresh", response_model=TokensOut, tags=["auth"])
async def refresh(body: RefreshIn, uow: UowDep, container: ContainerDep) -> TokensOut:
    pair = await AuthService(uow, container.throttle).refresh(body.refresh_token)
    return TokensOut(access_token=pair.access_token, refresh_token=pair.refresh_token)


@router.get("/auth/me", response_model=MeOut, tags=["auth"])
async def me(actor: ActorDep) -> MeOut:
    return MeOut(user_id=actor.user_id, tenant_id=actor.tenant_id, role=actor.role.value)
