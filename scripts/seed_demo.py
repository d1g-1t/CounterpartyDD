import asyncio
import os
from typing import Any
from uuid import uuid4

from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from counterparty_dd.api.app import create_app
from counterparty_dd.core.config import get_settings
from counterparty_dd.core.security import hash_password
from counterparty_dd.domain.enums import UserRole
from counterparty_dd.domain.identifiers import complete_inn, complete_ogrn
from counterparty_dd.infrastructure.container import build_container
from counterparty_dd.infrastructure.db.models import UserModel

DOMAIN = "demo-cdd.ru"
PASSWORD = os.environ.get("CDD_DEMO_PASSWORD", "demo-password-2026")

TARGET = {
    "legal_name": "ООО «Северный Терминал»",
    "inn": complete_inn("780100123"),
    "ogrn": complete_ogrn("117780012345"),
}
HOLDING = {
    "display_name": "ООО «Ладога Холдинг»",
    "inn": complete_inn("780200456"),
    "ogrn": complete_ogrn("118780045678"),
}
OFFSHORE = {"display_name": "Kestrel Ventures Ltd", "kind": "FOREIGN_STRUCTURE"}


async def ensure_users(container: Any) -> bool:
    async with container.session_factory() as session:
        exists = await session.scalar(select(UserModel).where(UserModel.email == f"admin@{DOMAIN}"))
        if exists is not None:
            return False
        tenant_id = uuid4()
        hashed = hash_password(PASSWORD)
        for role in UserRole:
            session.add(
                UserModel(
                    tenant_id=tenant_id,
                    email=f"{role.value.lower()}@{DOMAIN}",
                    full_name=f"Демо {role.value}",
                    role=role.value,
                    hashed_password=hashed,
                    created_at=container.clock(),
                )
            )
        await session.commit()
        return True


async def token(client: AsyncClient, role: UserRole) -> dict[str, str]:
    response = await client.post(
        "/api/v1/auth/login", json={"email": f"{role.value.lower()}@{DOMAIN}", "password": PASSWORD}
    )
    response.raise_for_status()
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


async def post(client: AsyncClient, path: str, headers: dict[str, str], body: dict[str, Any]) -> Any:
    response = await client.post(f"/api/v1{path}", headers=headers, json=body)
    response.raise_for_status()
    return response.json()


async def seed() -> None:
    container = build_container(get_settings())
    if not await ensure_users(container):
        print("Демо-данные уже загружены")
        await container.close()
        return
    app = create_app(container)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://seed") as client:
        analyst = await token(client, UserRole.ANALYST)
        officer = await token(client, UserRole.COMPLIANCE_OFFICER)
        disqualified = await post(
            client,
            "/watchlists",
            officer,
            {"name": "Реестр дисквалифицированных лиц (демо)", "list_kind": "DISQUALIFIED"},
        )
        await post(
            client,
            f"/watchlists/{disqualified['id']}/entries",
            officer,
            {"entries": [{"name": "Кравцов Денис Аркадьевич", "birth_date": "1979-05-14"}]},
        )
        internal = await post(
            client, "/watchlists", officer, {"name": "Внутренний стоп-лист (демо)", "list_kind": "INTERNAL"}
        )
        await post(
            client,
            f"/watchlists/{internal['id']}/entries",
            officer,
            {"entries": [{"name": "Kestrel Ventures Limited", "note": "Отказ в 2025 году по итогам проверки"}]},
        )
        case = await post(
            client, "/cases", analyst, {"title": "Договор перевалки грузов", "counterparty_type": "CONTRACTOR"}
        )
        case_id = case["id"]
        profile = await post(
            client, f"/counterparties/cases/{case_id}", analyst, {**TARGET, "registered_on": "2017-06-01"}
        )
        await post(
            client,
            f"/counterparties/cases/{case_id}/related-persons",
            analyst,
            {"full_name": "Кравцов Денис Аркадьевич", "relation_type": "DIRECTOR", "birth_date": "1979-05-14"},
        )
        nodes = {"target": profile["node_id"]}
        for key, body in (
            ("holding", {"kind": "LEGAL_ENTITY", **HOLDING}),
            ("offshore", OFFSHORE),
            ("orlova", {"kind": "PERSON", "display_name": "Орлова Мария Викторовна"}),
            ("zaitsev", {"kind": "PERSON", "display_name": "Зайцев Глеб Романович"}),
        ):
            nodes[key] = (await post(client, f"/ownership/cases/{case_id}/nodes", analyst, body))["id"]
        for source, target, basis, share in (
            ("holding", "target", "EQUITY", "70"),
            ("orlova", "target", "EQUITY", "30"),
            ("offshore", "holding", "EQUITY", "45"),
            ("zaitsev", "holding", "EQUITY", "55"),
            ("zaitsev", "target", "EXECUTIVE_BODY", None),
        ):
            await post(
                client,
                f"/ownership/cases/{case_id}/edges",
                analyst,
                {"source_id": nodes[source], "target_id": nodes[target], "basis": basis, "share_percent": share},
            )
        await post(client, f"/ownership/cases/{case_id}/beneficial-owners/recompute", analyst, {})
        await post(client, f"/screening/cases/{case_id}/run", analyst, {})
        await post(client, f"/tax-diligence/cases/{case_id}", analyst, {"facts": ["SINGLE_BANK"]})
    await container.close()
    print(f"Загружено: проверка {case['case_number']}, пользователи *@{DOMAIN}")


if __name__ == "__main__":
    asyncio.run(seed())
