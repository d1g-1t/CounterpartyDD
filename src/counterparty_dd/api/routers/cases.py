from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Query, status

from counterparty_dd.api.deps import ActorDep, UowDep
from counterparty_dd.api.schemas import (
    AssignIn,
    CaseIn,
    CaseOut,
    CasePatch,
    CompletenessOut,
    EventOut,
    EvidenceIn,
    EvidenceOut,
    MediaIn,
    MediaOut,
    TransitionIn,
)
from counterparty_dd.application.approvals import ApprovalService
from counterparty_dd.application.cases import CaseDraft, CaseService
from counterparty_dd.application.diligence import DiligenceService, EvidenceDraft, MediaDraft
from counterparty_dd.domain.enums import CaseStatus

router = APIRouter(prefix="/cases", tags=["cases"])


@router.post("", response_model=CaseOut, status_code=status.HTTP_201_CREATED)
async def create_case(body: CaseIn, actor: ActorDep, uow: UowDep) -> Any:
    return await CaseService(uow).create(
        actor, CaseDraft(body.title, body.counterparty_type, body.business_unit, body.owner_user_id)
    )


@router.get("", response_model=list[CaseOut])
async def list_cases(
    actor: ActorDep,
    uow: UowDep,
    case_status: Annotated[CaseStatus | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Any:
    return await CaseService(uow).search(actor, case_status, limit, offset)


@router.get("/{case_id}", response_model=CaseOut)
async def get_case(case_id: UUID, actor: ActorDep, uow: UowDep) -> Any:
    return await uow.case(actor, case_id)


@router.patch("/{case_id}", response_model=CaseOut)
async def patch_case(case_id: UUID, body: CasePatch, actor: ActorDep, uow: UowDep) -> Any:
    return await CaseService(uow).update(actor, case_id, body.title, body.business_unit, body.owner_user_id)


@router.post("/{case_id}/assign", response_model=CaseOut)
async def assign_case(case_id: UUID, body: AssignIn, actor: ActorDep, uow: UowDep) -> Any:
    return await CaseService(uow).update(actor, case_id, None, None, body.owner_user_id)


@router.post("/{case_id}/transition", response_model=CaseOut)
async def transition_case(case_id: UUID, body: TransitionIn, actor: ActorDep, uow: UowDep) -> Any:
    return await CaseService(uow).transition(actor, case_id, body.status, body.reason)


@router.get("/{case_id}/timeline", response_model=list[EventOut])
async def case_timeline(case_id: UUID, actor: ActorDep, uow: UowDep) -> Any:
    return await CaseService(uow).timeline(actor, case_id)


@router.get("/{case_id}/completeness", response_model=CompletenessOut)
async def case_completeness(case_id: UUID, actor: ActorDep, uow: UowDep) -> Any:
    result = await ApprovalService(uow).completeness(actor, case_id)
    return CompletenessOut(score=result.score, missing=list(result.missing), committee_ready=result.committee_ready)


@router.get("/{case_id}/committee-packet")
async def committee_packet(case_id: UUID, actor: ActorDep, uow: UowDep) -> dict[str, Any]:
    return await ApprovalService(uow).committee_packet(actor, case_id)


@router.post("/{case_id}/adverse-media", response_model=MediaOut, status_code=status.HTTP_201_CREATED)
async def add_media(case_id: UUID, body: MediaIn, actor: ActorDep, uow: UowDep) -> Any:
    draft = MediaDraft(body.title, body.severity, body.source_url, body.published_on, body.summary)
    return await DiligenceService(uow).add_media(actor, case_id, draft)


@router.post("/{case_id}/evidence", response_model=EvidenceOut, status_code=status.HTTP_201_CREATED)
async def add_evidence(case_id: UUID, body: EvidenceIn, actor: ActorDep, uow: UowDep) -> Any:
    draft = EvidenceDraft(body.title, body.evidence_type, body.sha256, body.file_name)
    return await DiligenceService(uow).add_evidence(actor, case_id, draft)


@router.get("/{case_id}/evidence", response_model=list[EvidenceOut])
async def list_evidence(case_id: UUID, actor: ActorDep, uow: UowDep) -> Any:
    return await DiligenceService(uow).evidence(actor, case_id)
