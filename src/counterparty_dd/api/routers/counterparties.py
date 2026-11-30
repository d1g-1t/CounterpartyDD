from typing import Any
from uuid import UUID

from fastapi import APIRouter, status

from counterparty_dd.api.deps import ActorDep, UowDep
from counterparty_dd.api.schemas import (
    CounterpartyIn,
    CounterpartyOut,
    CounterpartyView,
    PersonIn,
    PersonOut,
    RegistryIn,
)
from counterparty_dd.application.counterparties import (
    CounterpartyDraft,
    CounterpartyService,
    PersonDraft,
    RegistryUpdate,
)

router = APIRouter(prefix="/counterparties", tags=["counterparties"])


@router.post("/cases/{case_id}", response_model=CounterpartyOut, status_code=status.HTTP_201_CREATED)
async def register_counterparty(case_id: UUID, body: CounterpartyIn, actor: ActorDep, uow: UowDep) -> Any:
    draft = CounterpartyDraft(
        body.legal_name, body.inn, body.ogrn, body.country_code, body.address, body.registered_on, body.ubo_exemption
    )
    return await CounterpartyService(uow).register(actor, case_id, draft)


@router.get("/cases/{case_id}", response_model=CounterpartyView)
async def get_counterparty(case_id: UUID, actor: ActorDep, uow: UowDep) -> Any:
    service = CounterpartyService(uow)
    profile = await service.get(actor, case_id)
    persons = await service.persons(actor, case_id)
    return CounterpartyView(
        profile=CounterpartyOut.model_validate(profile) if profile else None,
        related_persons=[PersonOut.model_validate(p) for p in persons],
    )


@router.put("/cases/{case_id}/registry", response_model=CounterpartyOut)
async def update_registry(case_id: UUID, body: RegistryIn, actor: ActorDep, uow: UowDep) -> Any:
    update = RegistryUpdate(body.egrul_unreliable_since, body.pending_exclusion, body.registered_on)
    return await CounterpartyService(uow).update_registry(actor, case_id, update)


@router.post("/cases/{case_id}/related-persons", response_model=PersonOut, status_code=status.HTTP_201_CREATED)
async def add_related_person(case_id: UUID, body: PersonIn, actor: ActorDep, uow: UowDep) -> Any:
    draft = PersonDraft(body.full_name, body.relation_type, body.inn, body.birth_date, body.citizenship)
    return await CounterpartyService(uow).add_person(actor, case_id, draft)
