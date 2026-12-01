from typing import Any

from httpx import AsyncClient

from counterparty_dd.domain.enums import UserRole
from counterparty_dd.domain.identifiers import complete_inn, complete_ogrn

API = "/api/v1"
Headers = dict[UserRole, dict[str, str]]

TARGET_INN = complete_inn("770100000")
TARGET_OGRN = complete_ogrn("102770000001")
HOLDING_INN = complete_inn("770200000")
SHELL_INN = complete_inn("770300000")


async def call(client: AsyncClient, method: str, path: str, headers: dict[str, str], expected: int, **kw: Any) -> Any:
    response = await client.request(method, f"{API}{path}", headers=headers, **kw)
    assert response.status_code == expected, response.text
    return response.json() if response.content else None


async def open_case(client: AsyncClient, h: Headers, title: str = "Поставка металлопроката") -> dict[str, Any]:
    case = await call(
        client, "POST", "/cases", h[UserRole.ANALYST], 201, json={"title": title, "counterparty_type": "SUPPLIER"}
    )
    await call(
        client,
        "POST",
        f"/counterparties/cases/{case['id']}",
        h[UserRole.ANALYST],
        201,
        json={
            "legal_name": "ООО «Альфа Логистик»",
            "inn": TARGET_INN,
            "ogrn": TARGET_OGRN,
            "registered_on": "2019-03-01",
        },
    )
    return case


async def build_structure(client: AsyncClient, h: Headers, case_id: str) -> dict[str, str]:
    analyst = h[UserRole.ANALYST]
    profile = (await call(client, "GET", f"/counterparties/cases/{case_id}", analyst, 200))["profile"]
    ids = {"target": profile["node_id"]}
    for key, kind, name in (
        ("ivanov", "PERSON", "Иванов Пётр Сергеевич"),
        ("petrova", "PERSON", "Петрова Анна Игоревна"),
        ("holding", "LEGAL_ENTITY", "ООО «Бета Холдинг»"),
    ):
        node = await call(
            client, "POST", f"/ownership/cases/{case_id}/nodes", analyst, 201, json={"kind": kind, "display_name": name}
        )
        ids[key] = node["id"]
    for source, target, share in (
        ("holding", "target", "60"),
        ("petrova", "target", "40"),
        ("ivanov", "holding", "100"),
    ):
        await call(
            client,
            "POST",
            f"/ownership/cases/{case_id}/edges",
            analyst,
            201,
            json={"source_id": ids[source], "target_id": ids[target], "basis": "EQUITY", "share_percent": share},
        )
    return ids


async def full_flow(client: AsyncClient, h: Headers) -> dict[str, Any]:
    analyst, officer = h[UserRole.ANALYST], h[UserRole.COMPLIANCE_OFFICER]
    case = await open_case(client, h)
    case_id = case["id"]
    ids = await build_structure(client, h, case_id)
    analysis = await call(client, "POST", f"/ownership/cases/{case_id}/beneficial-owners/recompute", analyst, 200)
    assert analysis["status"] == "RESOLVED"
    owners = {o["name"]: o["effective_percent"] for o in analysis["beneficial_owners"]}
    assert owners == {"Иванов Пётр Сергеевич": "60.0000", "Петрова Анна Игоревна": "40.0000"}

    source = await call(
        client,
        "POST",
        "/watchlists",
        officer,
        201,
        json={"name": "Реестр дисквалифицированных (демо)", "list_kind": "DISQUALIFIED"},
    )
    await call(
        client,
        "POST",
        f"/watchlists/{source['id']}/entries",
        officer,
        201,
        json={"entries": [{"name": "Петрова Анна Игоревна"}, {"name": "Сидоров Олег"}]},
    )
    run = await call(client, "POST", f"/screening/cases/{case_id}/run", analyst, 200, json={})
    assert run["alerts_count"] == 1
    alert = (await call(client, "GET", f"/screening/cases/{case_id}/alerts", analyst, 200))[0]
    await call(
        client,
        "POST",
        f"/screening/alerts/{alert['id']}/dispose",
        analyst,
        200,
        json={"status": "ESCALATED", "reason": "Совпадение ФИО"},
    )
    await call(
        client,
        "POST",
        f"/screening/alerts/{alert['id']}/dispose",
        officer,
        200,
        json={"status": "DISMISSED", "reason": "Иная дата рождения по выписке"},
    )

    check = await call(
        client, "POST", f"/tax-diligence/cases/{case_id}", analyst, 201, json={"facts": ["RECENTLY_REGISTERED"]}
    )
    assert check["verdict"] == "LOW"
    await call(
        client,
        "POST",
        f"/cases/{case_id}/adverse-media",
        analyst,
        201,
        json={"title": "Публикаций не найдено", "severity": "LOW"},
    )
    await call(
        client,
        "POST",
        f"/cases/{case_id}/evidence",
        analyst,
        201,
        json={"title": "Выписка ЕГРЮЛ", "evidence_type": "REGISTRY_EXTRACT", "sha256": "a" * 64},
    )
    assessment = await call(
        client, "POST", f"/risk/cases/{case_id}/assessment", analyst, 201, json={"rationale": "Плановая оценка"}
    )
    assert assessment["level"] == "LOW"
    await call(client, "POST", f"/cases/{case_id}/transition", analyst, 200, json={"status": "UNDER_REVIEW"})
    ready = await call(client, "GET", f"/cases/{case_id}/completeness", analyst, 200)
    assert ready["committee_ready"] is True
    decision = await call(
        client,
        "POST",
        f"/approvals/cases/{case_id}/approval",
        officer,
        201,
        json={"status": "APPROVED", "note": "Согласовано"},
    )
    assert decision["risk_level"] == "LOW"
    monitoring = await call(
        client, "POST", f"/monitoring/cases/{case_id}/monitoring", analyst, 200, json={"interval_days": 30}
    )
    assert monitoring["status"] == "ACTIVE"
    verify = await call(client, "GET", "/audit/verify", h[UserRole.AUDITOR], 200)
    assert verify["valid"] is True
    return {"case_id": case_id, "ids": ids, "source_id": source["id"]}
