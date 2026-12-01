from datetime import UTC, date, datetime

import pytest
from hypothesis import given
from hypothesis import strategies as st

from counterparty_dd.domain import risk, tax_diligence
from counterparty_dd.domain.enums import (
    AlertStatus,
    ApprovalStatus,
    CaseStatus,
    CounterpartyType,
    ListKind,
    RiskLevel,
    Severity,
    UserRole,
)
from counterparty_dd.domain.errors import Conflict, Forbidden, InvalidTransition
from counterparty_dd.domain.ownership import UboStatus
from counterparty_dd.domain.policy import check_decision, check_transition, completeness, next_rescreen
from counterparty_dd.domain.screening import check_disposition, false_positive_ratio
from counterparty_dd.domain.tax_diligence import (
    CATALOG,
    FactClass,
    RegistryState,
    Verdict,
    assess,
    derive_registry_facts,
)
from counterparty_dd.domain.terms import add_months

codes = st.sets(st.sampled_from(sorted(CATALOG)))
order = tax_diligence.VERDICT_ORDER


@given(codes, codes)
def test_adding_facts_never_lowers_verdict(base: set[str], extra: set[str]) -> None:
    assert order.index(assess(base | extra).verdict) >= order.index(assess(base).verdict)


@given(
    st.sets(
        st.sampled_from(
            [c for c, d in CATALOG.items() if d.fact_class in (FactClass.NOT_STANDALONE, FactClass.CONTEXTUAL)]
        )
    )
)
def test_not_standalone_facts_alone_never_reach_high(facts: set[str]) -> None:
    assert assess(facts).verdict in (Verdict.LOW, Verdict.ELEVATED)


@pytest.mark.parametrize(
    ("facts", "verdict"),
    [
        (set(), Verdict.LOW),
        ({"UNAUTHORIZED_SIGNATORY"}, Verdict.LOW),
        ({"COUNTERPARTY_TAX_VIOLATIONS", "RECENTLY_REGISTERED"}, Verdict.LOW),
        ({"RECENTLY_REGISTERED", "ONE_OFF_DEAL", "SINGLE_BANK"}, Verdict.ELEVATED),
        ({"NO_RESOURCES"}, Verdict.ELEVATED),
        ({"NO_RESOURCES", "INTERMEDIARIES"}, Verdict.HIGH),
        ({"NO_RESOURCES", "PENDING_EXCLUSION"}, Verdict.HIGH),
        ({"EGRUL_UNRELIABLE", "UNAUTHORIZED_SIGNATORY"}, Verdict.HIGH),
        ({"PERFORMED_BY_THIRD_PARTY"}, Verdict.CONDITIONS_NOT_MET),
    ],
)
def test_verdict_examples(facts: set[str], verdict: Verdict) -> None:
    assert assess(facts).verdict is verdict


def test_unknown_fact_and_reason_for_weak_facts() -> None:
    with pytest.raises(ValueError, match="Неизвестные"):
        assess({"NOPE"})
    assert any("сами по себе" in r for r in assess({"UNAUTHORIZED_SIGNATORY"}).reasons)
    assert all(d.legal_ref for d in CATALOG.values())


def test_registry_facts_and_six_month_rule() -> None:
    state = RegistryState(unreliable_since=date(2026, 4, 16), pending_exclusion=True, disqualified_executive=True)
    assert derive_registry_facts(state, date(2026, 10, 16)) == {
        "EGRUL_UNRELIABLE",
        "PENDING_EXCLUSION",
        "DISQUALIFIED_EXECUTIVE",
    }
    assert "EXCLUSION_RISK" in derive_registry_facts(state, date(2026, 10, 17))
    assert derive_registry_facts(RegistryState(unreliable_since=date(2027, 1, 1)), date(2026, 10, 16)) == set()


@pytest.mark.parametrize(
    ("start", "months", "end"),
    [
        (date(2026, 8, 31), 6, date(2027, 2, 28)),
        (date(2027, 8, 31), 6, date(2028, 2, 29)),
        (date(2026, 1, 15), 12, date(2027, 1, 15)),
    ],
)
def test_add_months_uses_last_day_of_short_month(start: date, months: int, end: date) -> None:
    assert add_months(start, months) == end


def base_inputs(**overrides: object) -> risk.RiskInputs:
    values: dict[str, object] = {
        "counterparty_type": CounterpartyType.SUPPLIER,
        "tax_verdict": Verdict.LOW,
        "ubo_status": UboStatus.RESOLVED,
        "opaque_share_over_threshold": False,
        "open_alerts": 0,
        "confirmed_lists": frozenset(),
        "list_exposure_upstream": False,
        "adverse_media": (),
        "country_code": "RU",
    }
    values.update(overrides)
    return risk.RiskInputs(**values)  # type: ignore[arg-type]


risk_inputs = st.builds(
    risk.RiskInputs,
    counterparty_type=st.sampled_from(CounterpartyType),
    tax_verdict=st.none() | st.sampled_from(Verdict),
    ubo_status=st.none() | st.sampled_from(UboStatus),
    opaque_share_over_threshold=st.booleans(),
    open_alerts=st.integers(0, 20),
    confirmed_lists=st.frozensets(st.sampled_from(ListKind)),
    list_exposure_upstream=st.booleans(),
    adverse_media=st.lists(st.sampled_from(Severity), max_size=5).map(tuple),
    country_code=st.none() | st.sampled_from(["RU", "XX", "KZ"]),
    high_risk_countries=st.just(frozenset({"XX"})),
    completed_remediations=st.integers(0, 10),
)


@given(risk_inputs)
def test_risk_scores_are_bounded_and_consistent(inputs: risk.RiskInputs) -> None:
    result = risk.score(inputs)
    assert 0 <= result.residual <= result.inherent <= 100
    assert result.level is risk.level_for(result.residual)
    if result.overrides:
        assert result.level is RiskLevel.CRITICAL


@given(risk_inputs, st.integers(1, 5))
def test_more_open_alerts_never_decrease_risk(inputs: risk.RiskInputs, extra: int) -> None:
    more = risk.RiskInputs(
        **{**{f: getattr(inputs, f) for f in inputs.__dataclass_fields__}, "open_alerts": inputs.open_alerts + extra}
    )
    assert risk.score(more).inherent >= risk.score(inputs).inherent


def test_risk_overrides_and_mitigation() -> None:
    assert risk.score(base_inputs()).level is RiskLevel.LOW
    assert risk.score(base_inputs(confirmed_lists=frozenset({ListKind.SANCTIONS}))).level is RiskLevel.CRITICAL
    assert risk.score(base_inputs(list_exposure_upstream=True)).overrides
    assert risk.score(base_inputs(confirmed_lists=frozenset({ListKind.PEP}))).factors["screening"] == 70.0
    high = base_inputs(
        tax_verdict=Verdict.HIGH, ubo_status=None, country_code="XX", high_risk_countries=frozenset({"XX"})
    )
    result = risk.score(high)
    with_tasks = risk.score(
        risk.RiskInputs(**{**{f: getattr(high, f) for f in high.__dataclass_fields__}, "completed_remediations": 5})
    )
    assert with_tasks.residual == round(result.inherent * 0.7, 2)
    assert risk.score(base_inputs(country_code=None, opaque_share_over_threshold=True)).factors["ownership"] == 60.0


def test_case_transitions_and_roles() -> None:
    check_transition(CaseStatus.OPEN, CaseStatus.SCREENING, UserRole.ANALYST)
    with pytest.raises(InvalidTransition):
        check_transition(CaseStatus.OPEN, CaseStatus.APPROVED, UserRole.ADMIN)
    with pytest.raises(Forbidden):
        check_transition(CaseStatus.UNDER_REVIEW, CaseStatus.APPROVED, UserRole.ANALYST)


def full_flags(**overrides: bool) -> dict[str, bool]:
    keys = [
        "counterparty",
        "screening",
        "alerts_resolved",
        "ownership",
        "tax_check",
        "risk",
        "adverse_media",
        "evidence",
        "remediation_closed",
    ]
    return {k: overrides.get(k, True) for k in keys}


def test_completeness_scoring() -> None:
    assert completeness(full_flags()).score == 100.0
    partial = completeness(full_flags(tax_check=False, evidence=False))
    assert not partial.committee_ready
    assert partial.score == round(80 - 80 / 6 + 20 - 20 / 3, 1)
    assert completeness(full_flags(evidence=False)).committee_ready


def decide(status: ApprovalStatus, **kwargs: object) -> CaseStatus:
    values: dict[str, object] = {
        "case_status": CaseStatus.UNDER_REVIEW,
        "ready": completeness(full_flags()),
        "risk_level": RiskLevel.LOW,
        "reason": None,
        "decided_by": "approver",
        "case_owner": "analyst",
    }
    values.update(kwargs)
    return check_decision(status, **values)  # type: ignore[arg-type]


def test_approval_rules() -> None:
    assert decide(ApprovalStatus.APPROVED) is CaseStatus.APPROVED
    assert decide(ApprovalStatus.REJECTED, reason="Нет ресурсов") is CaseStatus.CLOSED
    with pytest.raises(Conflict):
        decide(ApprovalStatus.REJECTED)
    with pytest.raises(Conflict):
        decide(ApprovalStatus.CONDITIONALLY_APPROVED)
    with pytest.raises(Conflict, match="высоком риске"):
        decide(ApprovalStatus.APPROVED, risk_level=RiskLevel.CRITICAL)
    with pytest.raises(Conflict, match="Досье неполное"):
        decide(ApprovalStatus.APPROVED, ready=completeness(full_flags(risk=False)))
    with pytest.raises(Forbidden):
        decide(ApprovalStatus.APPROVED, decided_by="analyst")
    with pytest.raises(InvalidTransition):
        decide(ApprovalStatus.APPROVED, case_status=CaseStatus.OPEN)


def test_rescreen_interval() -> None:
    now = datetime(2026, 10, 16, tzinfo=UTC)
    assert (next_rescreen(RiskLevel.CRITICAL, now) - now).days == 30


def test_alert_dispositions_and_false_positive_ratio() -> None:
    check_disposition(AlertStatus.OPEN, AlertStatus.ESCALATED, can_approve=False)
    check_disposition(AlertStatus.ESCALATED, AlertStatus.CONFIRMED, can_approve=True)
    with pytest.raises(InvalidTransition):
        check_disposition(AlertStatus.ESCALATED, AlertStatus.DISMISSED, can_approve=False)
    with pytest.raises(InvalidTransition):
        check_disposition(AlertStatus.DISMISSED, AlertStatus.CONFIRMED, can_approve=True)
    assert (
        false_positive_ratio([AlertStatus.DISMISSED, AlertStatus.DISMISSED, AlertStatus.CONFIRMED, AlertStatus.OPEN])
        == 0.6667
    )
    assert false_positive_ratio([]) == 0.0
