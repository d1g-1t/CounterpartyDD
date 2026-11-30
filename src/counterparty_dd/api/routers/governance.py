from typing import Any
from uuid import UUID

from fastapi import APIRouter, status

from counterparty_dd.api.deps import ActorDep, UowDep
from counterparty_dd.api.schemas import (
    CaseOut,
    ChainOut,
    DecisionIn,
    DecisionOut,
    EventOut,
    MonitoringIn,
    MonitoringOut,
)
from counterparty_dd.application.analytics import AnalyticsService
from counterparty_dd.application.approvals import ApprovalService
from counterparty_dd.application.cases import CaseService
from counterparty_dd.application.monitoring import MonitoringService

router = APIRouter()


@router.post(
    "/approvals/cases/{case_id}/approval",
    response_model=DecisionOut,
    status_code=status.HTTP_201_CREATED,
    tags=["approvals"],
)
async def decide(case_id: UUID, body: DecisionIn, actor: ActorDep, uow: UowDep) -> Any:
    return await ApprovalService(uow).decide(actor, case_id, body.status, body.note, body.reason)


@router.get("/approvals/cases/{case_id}", response_model=list[DecisionOut], tags=["approvals"])
async def decisions(case_id: UUID, actor: ActorDep, uow: UowDep) -> Any:
    return await ApprovalService(uow).decisions(actor, case_id)


@router.post("/monitoring/cases/{case_id}/monitoring", response_model=MonitoringOut, tags=["monitoring"])
async def enable_monitoring(case_id: UUID, body: MonitoringIn, actor: ActorDep, uow: UowDep) -> Any:
    return await MonitoringService(uow).enable(actor, case_id, body.interval_days)


@router.post("/monitoring/cases/{case_id}/pause", response_model=MonitoringOut, tags=["monitoring"])
async def pause_monitoring(case_id: UUID, actor: ActorDep, uow: UowDep) -> Any:
    return await MonitoringService(uow).pause(actor, case_id)


@router.get("/analytics/risk-dashboard", tags=["analytics"])
async def dashboard(actor: ActorDep, uow: UowDep) -> dict[str, Any]:
    return await AnalyticsService(uow).dashboard(actor)


@router.get("/analytics/false-positive-ratio", tags=["analytics"])
async def false_positive_ratio(actor: ActorDep, uow: UowDep) -> dict[str, float]:
    return {"ratio": await AnalyticsService(uow).false_positive_ratio(actor)}


@router.get("/analytics/overdue-recertifications", tags=["analytics"])
async def overdue(actor: ActorDep, uow: UowDep) -> dict[str, int]:
    return {"count": await MonitoringService(uow).overdue(actor)}


@router.get("/analytics/high-risk-counterparties", response_model=list[CaseOut], tags=["analytics"])
async def high_risk(actor: ActorDep, uow: UowDep) -> Any:
    return await AnalyticsService(uow).high_risk(actor)


@router.get("/audit/cases/{case_id}/timeline", response_model=list[EventOut], tags=["audit"])
async def audit_timeline(case_id: UUID, actor: ActorDep, uow: UowDep) -> Any:
    return await CaseService(uow).timeline(actor, case_id)


@router.get("/audit/verify", response_model=ChainOut, tags=["audit"])
async def verify_chain(actor: ActorDep, uow: UowDep) -> Any:
    check = await uow.audit.verify(actor.tenant_id)
    return ChainOut(valid=check.valid, events=check.events, broken_at=check.broken_at)
