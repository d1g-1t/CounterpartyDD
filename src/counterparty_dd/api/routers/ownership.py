from typing import Any
from uuid import UUID

from fastapi import APIRouter, Response, status

from counterparty_dd.api.deps import ActorDep, UowDep
from counterparty_dd.api.schemas import AnalysisOut, EdgeIn, EdgeOut, GraphOut, NodeIn, NodeOut, OwnerOut
from counterparty_dd.application.ownership import EdgeDraft, NodeDraft, OwnershipService, to_percent
from counterparty_dd.domain.enums import UboBasis
from counterparty_dd.domain.ownership import UboStatus

router = APIRouter(prefix="/ownership", tags=["ownership"])

LAW = "Федерального закона № 115-ФЗ"
LEGAL_BASIS = {
    UboStatus.RESOLVED: f"ст. 3, п. 8 ст. 6.1 {LAW}: владение более 25 % капитала или возможность контроля",
    UboStatus.EXEMPT: f"абз. 2–7 пп. 2 п. 1 ст. 7 {LAW}: идентификация бенефициаров не проводится",
    UboStatus.EXECUTIVE_FALLBACK: f"абз. 8 пп. 2 п. 1 ст. 7 {LAW}: бенефициаром может быть признан ЕИО",
    UboStatus.UNRESOLVED: f"ст. 3 {LAW}: бенефициарный владелец — физическое лицо",
}


@router.post("/cases/{case_id}/nodes", response_model=NodeOut, status_code=status.HTTP_201_CREATED)
async def add_node(case_id: UUID, body: NodeIn, actor: ActorDep, uow: UowDep) -> Any:
    draft = NodeDraft(body.kind, body.display_name, body.inn, body.ogrn, body.birth_date, body.exemption)
    return await OwnershipService(uow).add_node(actor, case_id, draft)


@router.post("/cases/{case_id}/edges", response_model=EdgeOut, status_code=status.HTTP_201_CREATED)
async def add_edge(case_id: UUID, body: EdgeIn, actor: ActorDep, uow: UowDep) -> Any:
    draft = EdgeDraft(body.source_id, body.target_id, body.basis, body.share_percent, tuple(body.evidence))
    return await OwnershipService(uow).add_edge(actor, case_id, draft)


@router.delete("/edges/{edge_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_edge(edge_id: UUID, actor: ActorDep, uow: UowDep) -> Response:
    await OwnershipService(uow).delete_edge(actor, edge_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/cases/{case_id}/graph", response_model=GraphOut)
async def graph(case_id: UUID, actor: ActorDep, uow: UowDep) -> Any:
    nodes, edges = await OwnershipService(uow).view(actor, case_id)
    return GraphOut(nodes=[NodeOut.model_validate(n) for n in nodes], edges=[EdgeOut.model_validate(e) for e in edges])


@router.get("/cases/{case_id}/analysis", response_model=AnalysisOut)
async def live_analysis(case_id: UUID, actor: ActorDep, uow: UowDep) -> Any:
    analysis = await OwnershipService(uow).analyse(actor, case_id)
    return AnalysisOut(
        status=analysis.status.value,
        exemption=analysis.exemption.value if analysis.exemption else None,
        traced_percent=to_percent(analysis.traced_to_persons),
        opaque_percent=to_percent(max(analysis.opaque_share, 0)),
        flags=sorted(f.value for f in analysis.flags),
        owners={k: to_percent(v) for k, v in sorted(analysis.owners.items())},
        beneficial_owners=[
            OwnerOut(
                node_id=UUID(bo.node_id),
                name=bo.name,
                bases=sorted(b.value for b in bo.bases),
                effective_percent=to_percent(bo.effective_share),
                requires_decision=bo.requires_decision,
                paths=[{"nodes": list(p.nodes), "percent": str(to_percent(p.share))} for p in bo.paths],
            )
            for bo in analysis.beneficial_owners
        ],
        legal_basis=[LEGAL_BASIS[analysis.status]],
    )


async def _stored(case_id: UUID, actor: ActorDep, uow: UowDep) -> AnalysisOut:
    stored, owners = await OwnershipService(uow).stored(actor, case_id)
    if stored is None:
        return AnalysisOut(status=None)
    state = UboStatus(stored.status)
    return AnalysisOut(
        status=stored.status,
        exemption=stored.exemption,
        traced_percent=stored.traced_percent,
        opaque_percent=stored.opaque_percent,
        flags=stored.flags,
        beneficial_owners=[OwnerOut.model_validate(o) for o in owners],
        legal_basis=[LEGAL_BASIS[state]]
        + (
            ["Решение о признании ЕИО бенефициаром принимает проверяющий"]
            if any(UboBasis.EXECUTIVE_FALLBACK.value in o.bases for o in owners)
            else []
        ),
    )


@router.post("/cases/{case_id}/beneficial-owners/recompute", response_model=AnalysisOut)
async def recompute(case_id: UUID, actor: ActorDep, uow: UowDep) -> Any:
    await OwnershipService(uow).recompute(actor, case_id)
    return await _stored(case_id, actor, uow)


@router.get("/cases/{case_id}/beneficial-owners", response_model=AnalysisOut)
async def beneficial_owners(case_id: UUID, actor: ActorDep, uow: UowDep) -> Any:
    return await _stored(case_id, actor, uow)
