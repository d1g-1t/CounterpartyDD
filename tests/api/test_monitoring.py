from httpx import AsyncClient

from counterparty_dd.domain.enums import UserRole
from counterparty_dd.infrastructure.container import Container
from counterparty_dd.infrastructure.worker import run_monitoring_scan
from tests.conftest import Clock
from tests.flow import Headers, call, full_flow


async def test_monitoring_scan_reopens_case_on_new_hit(
    client: AsyncClient, headers: Headers, container: Container, clock: Clock
) -> None:
    result = await full_flow(client, headers)
    case_id = result["case_id"]
    assert await run_monitoring_scan(container) == 0
    await call(
        client,
        "POST",
        f"/watchlists/{result['source_id']}/entries",
        headers[UserRole.COMPLIANCE_OFFICER],
        201,
        json={"entries": [{"name": "Иванов Пётр Сергеевич"}]},
    )
    clock.advance(days=31)
    assert await run_monitoring_scan(container) == 1
    case = await call(client, "GET", f"/cases/{case_id}", headers[UserRole.ANALYST], 200)
    assert case["status"] == "UNDER_REVIEW"
    timeline = await call(client, "GET", f"/audit/cases/{case_id}/timeline", headers[UserRole.AUDITOR], 200)
    assert timeline[-1]["event_type"] == "CASE_REOPENED_BY_MONITORING"
    assert await run_monitoring_scan(container) == 0
    clock.advance(days=400)
    overdue = await call(client, "GET", "/analytics/overdue-recertifications", headers[UserRole.AUDITOR], 200)
    assert overdue["count"] == 1
    paused = await call(client, "POST", f"/monitoring/cases/{case_id}/pause", headers[UserRole.ANALYST], 200)
    assert paused["status"] == "PAUSED"
    assert await run_monitoring_scan(container) == 0


async def test_monitoring_requires_approved_case(client: AsyncClient, headers: Headers) -> None:
    case = await call(
        client,
        "POST",
        "/cases",
        headers[UserRole.ANALYST],
        201,
        json={"title": "Новая проверка", "counterparty_type": "OTHER"},
    )
    response = await client.post(
        f"/api/v1/monitoring/cases/{case['id']}/monitoring", headers=headers[UserRole.ANALYST], json={}
    )
    assert response.status_code == 409
