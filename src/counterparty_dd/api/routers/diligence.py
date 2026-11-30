from typing import Any
from uuid import UUID

from fastapi import APIRouter, status

from counterparty_dd.api.deps import ActorDep, UowDep
from counterparty_dd.api.schemas import (
    FactOut,
    RiskIn,
    RiskOut,
    TaskClose,
    TaskIn,
    TaskOut,
    TaxCheckIn,
    TaxCheckOut,
)
from counterparty_dd.application.diligence import DiligenceService
from counterparty_dd.domain.errors import NotFound
from counterparty_dd.domain.tax_diligence import CATALOG

router = APIRouter()


@router.get("/tax-diligence/catalog", response_model=list[FactOut], tags=["tax-diligence"])
async def catalog() -> list[FactOut]:
    return [
        FactOut(code=d.code, fact_class=d.fact_class.value, title=d.title, legal_ref=d.legal_ref)
        for d in CATALOG.values()
    ]


@router.post(
    "/tax-diligence/cases/{case_id}",
    response_model=TaxCheckOut,
    status_code=status.HTTP_201_CREATED,
    tags=["tax-diligence"],
)
async def tax_check(case_id: UUID, body: TaxCheckIn, actor: ActorDep, uow: UowDep) -> Any:
    return await DiligenceService(uow).tax_check(actor, case_id, set(body.facts), body.comment)


@router.get("/tax-diligence/cases/{case_id}", response_model=list[TaxCheckOut], tags=["tax-diligence"])
async def tax_checks(case_id: UUID, actor: ActorDep, uow: UowDep) -> Any:
    return await DiligenceService(uow).tax_checks(actor, case_id)


@router.post(
    "/risk/cases/{case_id}/assessment", response_model=RiskOut, status_code=status.HTTP_201_CREATED, tags=["risk"]
)
async def assess(case_id: UUID, body: RiskIn, actor: ActorDep, uow: UowDep) -> Any:
    return await DiligenceService(uow).assess_risk(actor, case_id, body.rationale)


@router.get("/risk/cases/{case_id}/assessment", response_model=RiskOut, tags=["risk"])
async def latest_assessment(case_id: UUID, actor: ActorDep, uow: UowDep) -> Any:
    await uow.case(actor, case_id)
    found = await DiligenceService(uow).latest_risk(case_id)
    if found is None:
        raise NotFound("Оценка риска ещё не проводилась")
    return found


@router.post(
    "/risk/cases/{case_id}/remediation-tasks",
    response_model=TaskOut,
    status_code=status.HTTP_201_CREATED,
    tags=["risk"],
)
async def create_task(case_id: UUID, body: TaskIn, actor: ActorDep, uow: UowDep) -> Any:
    return await DiligenceService(uow).create_task(
        actor, case_id, body.title, body.description, body.owner_user_id, body.due_at
    )


@router.get("/risk/cases/{case_id}/remediation-tasks", response_model=list[TaskOut], tags=["risk"])
async def list_tasks(case_id: UUID, actor: ActorDep, uow: UowDep) -> Any:
    return await DiligenceService(uow).tasks(actor, case_id)


@router.post("/risk/remediation-tasks/{task_id}/close", response_model=TaskOut, tags=["risk"])
async def close_task(task_id: UUID, body: TaskClose, actor: ActorDep, uow: UowDep) -> Any:
    return await DiligenceService(uow).close_task(actor, task_id, body.status)
