from httpx import AsyncClient

from counterparty_dd.domain.enums import UserRole
from tests.conftest import Clock, Tenant, create_tenant, login
from tests.flow import API, Headers, build_structure, call, full_flow, open_case


async def test_health_and_auth(client: AsyncClient, tenant: Tenant, headers: Headers) -> None:
    assert (await client.get(f"{API}/health")).json() == {"status": "ok"}
    me = await call(client, "GET", "/auth/me", headers[UserRole.ANALYST], 200)
    assert me["tenant_id"] == str(tenant.id)
    tokens = (
        await client.post(
            f"{API}/auth/login", json={"email": tenant.users[UserRole.ADMIN].email, "password": "demo-password-2026"}
        )
    ).json()
    refreshed = await client.post(f"{API}/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
    assert refreshed.status_code == 200
    assert (await client.post(f"{API}/auth/refresh", json={"refresh_token": tokens["access_token"]})).status_code == 401
    assert (await client.get(f"{API}/auth/me")).status_code == 401
    assert (
        await client.get(f"{API}/auth/me", headers={"Authorization": f"Bearer {tokens['refresh_token']}"})
    ).status_code == 401


async def test_login_is_throttled(client: AsyncClient, tenant: Tenant) -> None:
    email = tenant.users[UserRole.ANALYST].email
    for _ in range(5):
        assert (await client.post(f"{API}/auth/login", json={"email": email, "password": "wrong"})).status_code == 401
    blocked = await client.post(f"{API}/auth/login", json={"email": email, "password": "demo-password-2026"})
    assert blocked.status_code == 429


async def test_full_flow_and_committee_packet(client: AsyncClient, headers: Headers) -> None:
    result = await full_flow(client, headers)
    case_id = result["case_id"]
    packet = await call(client, "GET", f"/cases/{case_id}/committee-packet", headers[UserRole.AUDITOR], 200)
    assert packet["case"]["status"] == "MONITORED"
    assert len(packet["evidence"]["pack_sha256"]) == 64
    assert packet["audit_chain_valid"] is True
    assert packet["completeness"]["committee_ready"] is True
    timeline = await call(client, "GET", f"/audit/cases/{case_id}/timeline", headers[UserRole.AUDITOR], 200)
    assert [e["seq"] for e in timeline] == sorted(e["seq"] for e in timeline)
    assert {"CASE_OPENED", "UBO_RECOMPUTED", "APPROVAL_RECORDED"} <= {e["event_type"] for e in timeline}
    assert timeline == await call(client, "GET", f"/cases/{case_id}/timeline", headers[UserRole.AUDITOR], 200)
    dashboard = await call(client, "GET", "/analytics/risk-dashboard", headers[UserRole.AUDITOR], 200)
    assert dashboard["cases_by_risk"] == {"LOW": 1}
    assert dashboard["open_alerts"] == 0
    assert dashboard["cases_by_status"] == {"MONITORED": 1}
    ratio = await call(client, "GET", "/analytics/false-positive-ratio", headers[UserRole.AUDITOR], 200)
    assert ratio["ratio"] == 1.0
    assert await call(client, "GET", "/analytics/high-risk-counterparties", headers[UserRole.AUDITOR], 200) == []
    assert (await call(client, "GET", "/analytics/overdue-recertifications", headers[UserRole.AUDITOR], 200))[
        "count"
    ] == 0
    approvals = await call(client, "GET", f"/approvals/cases/{case_id}", headers[UserRole.AUDITOR], 200)
    assert approvals[0]["status"] == "APPROVED"
    paused = await call(client, "POST", f"/monitoring/cases/{case_id}/pause", headers[UserRole.ANALYST], 200)
    assert paused["status"] == "PAUSED"


async def test_tenant_isolation(client: AsyncClient, container, headers: Headers) -> None:  # type: ignore[no-untyped-def]
    case = await open_case(client, headers)
    other = await create_tenant(container, prefix="other-")
    stranger = await login(client, other.users[UserRole.ADMIN].email)
    for path in (
        f"/cases/{case['id']}",
        f"/counterparties/cases/{case['id']}",
        f"/ownership/cases/{case['id']}/graph",
        f"/audit/cases/{case['id']}/timeline",
    ):
        assert (await client.get(f"{API}{path}", headers=stranger)).status_code == 404
    assert await call(client, "GET", "/cases", stranger, 200) == []
    patched = await client.patch(f"{API}/cases/{case['id']}", headers=stranger, json={"title": "Чужое"})
    assert patched.status_code == 404
    assigned = await client.post(
        f"{API}/cases/{case['id']}/assign",
        headers=headers[UserRole.ADMIN],
        json={"owner_user_id": str(other.users[UserRole.ANALYST].id)},
    )
    assert assigned.status_code == 404


async def test_roles_are_enforced(client: AsyncClient, headers: Headers) -> None:
    auditor = headers[UserRole.AUDITOR]
    denied = await client.post(
        f"{API}/cases", headers=auditor, json={"title": "Проверка", "counterparty_type": "SUPPLIER"}
    )
    assert denied.status_code == 403
    assert (
        await client.post(
            f"{API}/watchlists", headers=headers[UserRole.ANALYST], json={"name": "Список", "list_kind": "INTERNAL"}
        )
    ).status_code == 403
    case = await open_case(client, headers)
    await call(
        client, "POST", f"/cases/{case['id']}/transition", headers[UserRole.ANALYST], 200, json={"status": "SCREENING"}
    )
    await call(
        client,
        "POST",
        f"/cases/{case['id']}/transition",
        headers[UserRole.ANALYST],
        200,
        json={"status": "UNDER_REVIEW"},
    )
    forbidden = await client.post(
        f"{API}/cases/{case['id']}/transition", headers=headers[UserRole.ANALYST], json={"status": "CLOSED"}
    )
    assert forbidden.status_code == 403
    invalid = await client.post(
        f"{API}/cases/{case['id']}/transition", headers=headers[UserRole.ADMIN], json={"status": "OPEN"}
    )
    assert invalid.status_code == 409


async def test_four_eyes_and_incomplete_dossier(client: AsyncClient, tenant: Tenant, headers: Headers) -> None:
    officer = headers[UserRole.COMPLIANCE_OFFICER]
    case = await call(
        client,
        "POST",
        "/cases",
        officer,
        201,
        json={"title": "Собственная проверка", "counterparty_type": "PARTNER"},
    )
    assert case["owner_user_id"] == str(tenant.users[UserRole.COMPLIANCE_OFFICER].id)
    await call(client, "POST", f"/cases/{case['id']}/transition", officer, 200, json={"status": "SCREENING"})
    await call(client, "POST", f"/cases/{case['id']}/transition", officer, 200, json={"status": "UNDER_REVIEW"})
    own = await client.post(
        f"{API}/approvals/cases/{case['id']}/approval", headers=officer, json={"status": "APPROVED"}
    )
    assert own.status_code == 403
    incomplete = await client.post(
        f"{API}/approvals/cases/{case['id']}/approval", headers=headers[UserRole.ADMIN], json={"status": "APPROVED"}
    )
    assert incomplete.status_code == 409
    assert "Досье неполное" in incomplete.json()["detail"]
    rejected = await call(
        client,
        "POST",
        f"/approvals/cases/{case['id']}/approval",
        headers[UserRole.ADMIN],
        201,
        json={"status": "REJECTED", "reason": "Не представлены документы"},
    )
    assert rejected["status"] == "REJECTED"
    assert (await call(client, "GET", f"/cases/{case['id']}", officer, 200))["status"] == "CLOSED"


async def test_case_listing_patch_and_validation(client: AsyncClient, tenant: Tenant, headers: Headers) -> None:
    analyst = headers[UserRole.ANALYST]
    case = await open_case(client, headers)
    patched = await call(
        client,
        "PATCH",
        f"/cases/{case['id']}",
        analyst,
        200,
        json={"title": "Поставка труб", "business_unit": "Снабжение"},
    )
    assert patched["title"] == "Поставка труб"
    assigned = await call(
        client,
        "POST",
        f"/cases/{case['id']}/assign",
        headers[UserRole.ADMIN],
        200,
        json={"owner_user_id": str(tenant.users[UserRole.ADMIN].id)},
    )
    assert assigned["owner_user_id"] == str(tenant.users[UserRole.ADMIN].id)
    listed = await call(client, "GET", "/cases?status=OPEN&limit=10", analyst, 200)
    assert [c["id"] for c in listed] == [case["id"]]
    assert patched["case_number"].startswith("DD-2026-")
    bad_inn = await client.post(
        f"{API}/counterparties/cases/{case['id']}",
        headers=analyst,
        json={"legal_name": "ООО Ромашка", "inn": "7701000001"},
    )
    assert bad_inn.status_code in (409, 422)
    duplicate = await client.post(
        f"{API}/counterparties/cases/{case['id']}", headers=analyst, json={"legal_name": "ООО Ромашка"}
    )
    assert duplicate.status_code == 409
    assert (await client.get(f"{API}/cases/00000000-0000-0000-0000-000000000000", headers=analyst)).status_code == 404


async def test_ownership_graph_editing_and_cycles(client: AsyncClient, headers: Headers) -> None:
    analyst = headers[UserRole.ANALYST]
    case = await open_case(client, headers)
    ids = await build_structure(client, headers, case["id"])
    graph = await call(client, "GET", f"/ownership/cases/{case['id']}/graph", analyst, 200)
    assert len(graph["nodes"]) == 4
    assert len(graph["edges"]) == 3
    over = await client.post(
        f"{API}/ownership/cases/{case['id']}/edges",
        headers=analyst,
        json={"source_id": ids["ivanov"], "target_id": ids["target"], "basis": "EQUITY", "share_percent": "10"},
    )
    assert over.status_code == 422
    loop = await client.post(
        f"{API}/ownership/cases/{case['id']}/edges",
        headers=analyst,
        json={"source_id": ids["target"], "target_id": ids["ivanov"], "basis": "EQUITY", "share_percent": "10"},
    )
    assert loop.status_code == 422
    edge_id = next(e["id"] for e in graph["edges"] if e["source_id"] == ids["petrova"])
    assert (await client.delete(f"{API}/ownership/edges/{edge_id}", headers=analyst)).status_code == 204
    live = await call(client, "GET", f"/ownership/cases/{case['id']}/analysis", analyst, 200)
    assert live["opaque_percent"] == "40.0000"
    assert "OPAQUE_SHARE" in live["flags"]
    empty = await call(client, "GET", f"/ownership/cases/{case['id']}/beneficial-owners", analyst, 200)
    assert empty["status"] is None


async def test_upstream_list_hit_forces_critical(client: AsyncClient, headers: Headers) -> None:
    analyst, officer = headers[UserRole.ANALYST], headers[UserRole.COMPLIANCE_OFFICER]
    case = await open_case(client, headers)
    await build_structure(client, headers, case["id"])
    source = await call(
        client,
        "POST",
        "/watchlists",
        officer,
        201,
        json={"name": "Перечень (демо)", "list_kind": "TERRORISM_EXTREMISM"},
    )
    await call(
        client,
        "POST",
        f"/watchlists/{source['id']}/entries",
        officer,
        201,
        json={"entries": [{"name": "ООО Бета Холдинг"}]},
    )
    await call(client, "POST", f"/screening/cases/{case['id']}/run", analyst, 200, json={"threshold": 0.8})
    alert = (await call(client, "GET", f"/screening/cases/{case['id']}/alerts?status=OPEN", analyst, 200))[0]
    assert alert["subject_type"] == "OWNERSHIP:LEGAL_ENTITY"
    await call(
        client,
        "POST",
        f"/screening/alerts/{alert['id']}/dispose",
        officer,
        200,
        json={"status": "CONFIRMED", "reason": "Совпали ИНН и наименование"},
    )
    risk = await call(
        client, "POST", f"/risk/cases/{case['id']}/assessment", analyst, 201, json={"rationale": "После скрининга"}
    )
    assert risk["level"] == "CRITICAL"
    assert risk["overrides"]
    latest = await call(client, "GET", f"/risk/cases/{case['id']}/assessment", analyst, 200)
    assert latest["id"] == risk["id"]
    high = await call(client, "GET", "/analytics/high-risk-counterparties", analyst, 200)
    assert [c["id"] for c in high] == [case["id"]]


async def test_registry_signals_feed_tax_check(client: AsyncClient, headers: Headers) -> None:
    analyst = headers[UserRole.ANALYST]
    case = await open_case(client, headers)
    await call(
        client,
        "PUT",
        f"/counterparties/cases/{case['id']}/registry",
        analyst,
        200,
        json={"egrul_unreliable_since": "2026-01-10"},
    )
    director = await call(
        client,
        "POST",
        f"/counterparties/cases/{case['id']}/related-persons",
        analyst,
        201,
        json={"full_name": "Смирнов Илья Олегович", "relation_type": "DIRECTOR"},
    )
    assert director["normalized_name"]
    check = await call(
        client, "POST", f"/tax-diligence/cases/{case['id']}", analyst, 201, json={"facts": ["UNAUTHORIZED_SIGNATORY"]}
    )
    assert {"EGRUL_UNRELIABLE", "EXCLUSION_RISK"} <= set(check["facts"])
    assert check["verdict"] == "HIGH"
    unknown = await client.post(
        f"{API}/tax-diligence/cases/{case['id']}", headers=analyst, json={"facts": ["NOT_A_FACT"]}
    )
    assert unknown.status_code == 422
    catalog = await call(client, "GET", "/tax-diligence/catalog", analyst, 200)
    assert all(item["legal_ref"] for item in catalog)
    assert len(await call(client, "GET", f"/tax-diligence/cases/{case['id']}", analyst, 200)) == 1


async def test_remediation_tasks_reduce_residual(client: AsyncClient, headers: Headers) -> None:
    analyst = headers[UserRole.ANALYST]
    case = await open_case(client, headers)
    await call(client, "POST", f"/tax-diligence/cases/{case['id']}", analyst, 201, json={"facts": ["NO_RESOURCES"]})
    before = await call(
        client, "POST", f"/risk/cases/{case['id']}/assessment", analyst, 201, json={"rationale": "Первичная оценка"}
    )
    task = await call(
        client,
        "POST",
        f"/risk/cases/{case['id']}/remediation-tasks",
        analyst,
        201,
        json={"title": "Запросить документы", "description": "Договоры аренды и штат"},
    )
    done = await call(
        client, "POST", f"/risk/remediation-tasks/{task['id']}/close", analyst, 200, json={"status": "DONE"}
    )
    assert done["closed_at"]
    again = await client.post(
        f"{API}/risk/remediation-tasks/{task['id']}/close", headers=analyst, json={"status": "DONE"}
    )
    assert again.status_code == 409
    after = await call(
        client, "POST", f"/risk/cases/{case['id']}/assessment", analyst, 201, json={"rationale": "После устранения"}
    )
    assert after["residual"] < before["residual"]
    assert len(await call(client, "GET", f"/risk/cases/{case['id']}/remediation-tasks", analyst, 200)) == 1
    assert await call(client, "GET", f"/cases/{case['id']}/evidence", analyst, 200) == []


async def test_watchlist_management_and_rescreen(client: AsyncClient, headers: Headers, clock: Clock) -> None:
    officer, analyst = headers[UserRole.COMPLIANCE_OFFICER], headers[UserRole.ANALYST]
    case = await open_case(client, headers)
    source = await call(
        client, "POST", "/watchlists", officer, 201, json={"name": "Внутренний стоп-лист", "list_kind": "INTERNAL"}
    )
    added = await call(
        client,
        "POST",
        f"/watchlists/{source['id']}/entries",
        officer,
        201,
        json={"entries": [{"name": "ООО Альфа Логистик"}]},
    )
    assert added == {"added": 1}
    await call(client, "PATCH", f"/watchlists/{source['id']}", officer, 200, json={"active": False})
    run = await call(client, "POST", f"/screening/cases/{case['id']}/rescreen", analyst, 200)
    assert run["alerts_count"] == 0
    assert len(await call(client, "GET", "/watchlists", analyst, 200)) == 1
    readiness = await client.get(f"{API}/health/ready")
    assert readiness.status_code in (200, 503)
