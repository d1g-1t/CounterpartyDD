from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Query, status

from counterparty_dd.api.deps import ActorDep, UowDep
from counterparty_dd.api.schemas import AlertOut, DisposeIn, EntriesIn, RunIn, RunOut, SourceIn, SourceOut, SourcePatch
from counterparty_dd.application.screening import EntryDraft, ScreeningService, WatchlistService
from counterparty_dd.domain.enums import AlertStatus

router = APIRouter()


@router.post("/watchlists", response_model=SourceOut, status_code=status.HTTP_201_CREATED, tags=["watchlists"])
async def create_source(body: SourceIn, actor: ActorDep, uow: UowDep) -> Any:
    return await WatchlistService(uow).create_source(actor, body.name, body.list_kind, body.version_label)


@router.get("/watchlists", response_model=list[SourceOut], tags=["watchlists"])
async def list_sources(actor: ActorDep, uow: UowDep) -> Any:
    return await WatchlistService(uow).sources(actor)


@router.patch("/watchlists/{source_id}", response_model=SourceOut, tags=["watchlists"])
async def toggle_source(source_id: UUID, body: SourcePatch, actor: ActorDep, uow: UowDep) -> Any:
    return await WatchlistService(uow).set_active(actor, source_id, body.active)


@router.post("/watchlists/{source_id}/entries", status_code=status.HTTP_201_CREATED, tags=["watchlists"])
async def add_entries(source_id: UUID, body: EntriesIn, actor: ActorDep, uow: UowDep) -> dict[str, int]:
    drafts = [EntryDraft(e.name, e.inn, e.ogrn, e.birth_date, e.note) for e in body.entries]
    return {"added": await WatchlistService(uow).add_entries(actor, source_id, drafts)}


@router.post("/screening/cases/{case_id}/run", response_model=RunOut, tags=["screening"])
async def run_screening(case_id: UUID, body: RunIn, actor: ActorDep, uow: UowDep) -> Any:
    return await ScreeningService(uow).run(actor, case_id, body.threshold)


@router.post("/screening/cases/{case_id}/rescreen", response_model=RunOut, tags=["screening"])
async def rescreen(case_id: UUID, actor: ActorDep, uow: UowDep) -> Any:
    return await ScreeningService(uow).run(actor, case_id, None)


@router.get("/screening/cases/{case_id}/alerts", response_model=list[AlertOut], tags=["screening"])
async def list_alerts(
    case_id: UUID,
    actor: ActorDep,
    uow: UowDep,
    alert_status: Annotated[AlertStatus | None, Query(alias="status")] = None,
) -> Any:
    return await ScreeningService(uow).alerts(actor, case_id, alert_status)


@router.post("/screening/alerts/{alert_id}/dispose", response_model=AlertOut, tags=["screening"])
async def dispose_alert(alert_id: UUID, body: DisposeIn, actor: ActorDep, uow: UowDep) -> Any:
    return await ScreeningService(uow).dispose(actor, alert_id, body.status, body.reason)
