from fractions import Fraction

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from counterparty_dd.domain.enums import EdgeBasis, NodeKind, UboBasis, UboExemption
from counterparty_dd.domain.errors import OwnershipError
from counterparty_dd.domain.ownership import Edge, Flag, Node, OwnershipGraph, UboStatus


def person(i: int) -> Node:
    return Node(f"P{i}", NodeKind.PERSON, f"Person {i}")


def entity(i: int, exemption: UboExemption | None = None) -> Node:
    return Node(f"E{i}", NodeKind.LEGAL_ENTITY, f"Entity {i}", exemption)


def eq(source: str, target: str, percent: str) -> Edge:
    return Edge(source, target, EdgeBasis.EQUITY, Fraction(percent) / 100)


@st.composite
def ownership_structures(draw: st.DrawFn, cyclic: bool) -> tuple[list[Node], list[Edge]]:
    n_entities = draw(st.integers(1, 5))
    n_persons = draw(st.integers(1, 4))
    nodes = [entity(i) for i in range(n_entities)] + [person(i) for i in range(n_persons)]
    edges: list[Edge] = []
    for j in range(n_entities):
        entity_pool = [f"E{i}" for i in range(n_entities) if (i != j if cyclic else i > j)]
        holders = draw(st.lists(st.sampled_from(entity_pool), unique=True, max_size=3)) if entity_pool else []
        persons = draw(
            st.lists(st.sampled_from([f"P{i}" for i in range(n_persons)]), unique=True, min_size=1, max_size=3)
        )
        chosen = holders + persons
        weights = draw(st.lists(st.integers(1, 100), min_size=len(chosen), max_size=len(chosen)))
        total = sum(weights)
        edges.extend(
            Edge(h, f"E{j}", EdgeBasis.EQUITY, Fraction(w, total)) for h, w in zip(chosen, weights, strict=True)
        )
    return nodes, edges


def path_sum(edges: list[Edge], source: str, target: str) -> Fraction:
    if source == target:
        return Fraction(1)
    return sum(
        (e.share * path_sum(edges, e.target, target) for e in edges if e.source == source and e.share is not None),
        Fraction(0),
    )


@settings(max_examples=150, deadline=None)
@given(ownership_structures(cyclic=False))
def test_dag_integrated_ownership_equals_sum_over_paths(structure: tuple[list[Node], list[Edge]]) -> None:
    nodes, edges = structure
    owners = OwnershipGraph(nodes, edges).integrated_ownership("E0")
    for node in nodes:
        if node.id != "E0":
            assert owners.get(node.id, Fraction(0)) == path_sum(edges, node.id, "E0")


@settings(max_examples=150, deadline=None)
@given(ownership_structures(cyclic=True))
def test_fully_owned_structures_attribute_exactly_100_percent_to_people(
    structure: tuple[list[Node], list[Edge]],
) -> None:
    nodes, edges = structure
    graph = OwnershipGraph(nodes, edges)
    analysis = graph.analyse("E0")
    assert analysis.traced_to_persons == 1
    assert analysis.opaque_share == 0
    assert all(0 < share <= 1 for share in analysis.owners.values())


@settings(max_examples=150, deadline=None)
@given(ownership_structures(cyclic=True))
def test_solution_satisfies_fixed_point_equation(structure: tuple[list[Node], list[Edge]]) -> None:
    nodes, edges = structure
    owners = OwnershipGraph(nodes, edges).integrated_ownership("E0")
    for node in nodes:
        expected = Fraction(0)
        for e in edges:
            if e.source == node.id and e.share is not None:
                expected += e.share * (int(e.target == "E0") + owners.get(e.target, Fraction(0)))
        assert owners.get(node.id, Fraction(0)) == expected


@settings(max_examples=100, deadline=None)
@given(ownership_structures(cyclic=False))
def test_ubo_by_ownership_iff_strictly_more_than_quarter(structure: tuple[list[Node], list[Edge]]) -> None:
    nodes, edges = structure
    analysis = OwnershipGraph(nodes, edges).analyse("E0")
    by_ownership = {bo.node_id for bo in analysis.beneficial_owners if UboBasis.OWNERSHIP in bo.bases}
    expected = {n for n, s in analysis.owners.items() if n.startswith("P") and s > Fraction(1, 4)}
    assert by_ownership == expected


@settings(max_examples=100, deadline=None)
@given(st.integers(1, 99), st.integers(1, 99))
def test_two_level_chain_multiplies_shares(outer: int, inner: int) -> None:
    graph = OwnershipGraph([person(0), entity(0), entity(1)], [eq("P0", "E1", str(outer)), eq("E1", "E0", str(inner))])
    assert graph.integrated_ownership("E0")["P0"] == Fraction(outer * inner, 10000)


def test_exactly_25_percent_is_not_beneficial_owner() -> None:
    nodes = [entity(0), *(person(i) for i in range(4))]
    edges = [eq(f"P{i}", "E0", "25") for i in range(4)]
    analysis = OwnershipGraph(nodes, edges).analyse("E0")
    assert analysis.status is UboStatus.UNRESOLVED
    assert Flag.NO_EXECUTIVE in analysis.flags


def test_slightly_more_than_25_percent_is_beneficial_owner() -> None:
    nodes = [entity(0), person(0), person(1)]
    analysis = OwnershipGraph(nodes, [eq("P0", "E0", "25.0001"), eq("P1", "E0", "74.9999")]).analyse("E0")
    assert {bo.node_id for bo in analysis.beneficial_owners} == {"P0", "P1"}


def test_cross_holding_example() -> None:
    nodes = [entity(0), entity(1), person(0), person(1)]
    edges = [eq("E1", "E0", "50"), eq("E0", "E1", "50"), eq("P0", "E0", "50"), eq("P1", "E1", "50")]
    analysis = OwnershipGraph(nodes, edges).analyse("E0")
    assert analysis.owners["P0"] == Fraction(2, 3)
    assert analysis.owners["P1"] == Fraction(1, 3)
    assert Flag.CROSS_HOLDING in analysis.flags


def test_closed_loop_without_external_owners_is_rejected() -> None:
    graph = OwnershipGraph([entity(0), entity(1)], [eq("E0", "E1", "100"), eq("E1", "E0", "100")])
    with pytest.raises(OwnershipError, match="Замкнутое кольцо"):
        graph.integrated_ownership("E0")


def test_control_without_equity_makes_beneficial_owner() -> None:
    nodes = [entity(0), entity(1), person(0), person(1)]
    edges = [eq("P0", "E0", "90"), eq("E1", "E0", "10"), Edge("P1", "E1", EdgeBasis.CONTROL), eq("P0", "E1", "100")]
    analysis = OwnershipGraph(nodes, edges).analyse("E0")
    bases = {bo.node_id: bo.bases for bo in analysis.beneficial_owners}
    assert bases["P0"] == {UboBasis.OWNERSHIP, UboBasis.CONTROL}
    assert "P1" not in bases


def test_majority_chain_gives_control_below_ownership_threshold() -> None:
    nodes = [entity(0), entity(1), entity(2), person(0), person(1)]
    edges = [
        eq("P0", "E2", "51"),
        eq("P1", "E2", "49"),
        eq("E2", "E1", "51"),
        eq("P1", "E1", "49"),
        eq("E1", "E0", "51"),
        eq("P1", "E0", "49"),
    ]
    analysis = OwnershipGraph(nodes, edges).analyse("E0")
    p0 = next(bo for bo in analysis.beneficial_owners if bo.node_id == "P0")
    assert p0.bases == {UboBasis.CONTROL}
    assert p0.effective_share == Fraction(51**3, 100**3)


def test_nominee_is_looked_through() -> None:
    nodes = [entity(0), person(0), person(1), person(2)]
    edges = [eq("P1", "E0", "60"), eq("P2", "E0", "40"), Edge("P0", "P1", EdgeBasis.NOMINEE)]
    analysis = OwnershipGraph(nodes, edges).analyse("E0")
    assert {bo.node_id for bo in analysis.beneficial_owners} == {"P0", "P2"}


def test_executive_fallback_when_no_beneficial_owner() -> None:
    nodes = [entity(0), entity(1), person(0)]
    edges = [eq("E1", "E0", "100"), Edge("P0", "E0", EdgeBasis.EXECUTIVE_BODY)]
    analysis = OwnershipGraph(nodes, edges).analyse("E0")
    assert analysis.status is UboStatus.EXECUTIVE_FALLBACK
    assert analysis.beneficial_owners[0].requires_decision
    assert Flag.OPAQUE_SHARE in analysis.flags


def test_managing_company_cannot_be_fallback() -> None:
    nodes = [entity(0), entity(1)]
    analysis = OwnershipGraph(nodes, [Edge("E1", "E0", EdgeBasis.EXECUTIVE_BODY)]).analyse("E0")
    assert analysis.status is UboStatus.UNRESOLVED
    assert Flag.MANAGING_COMPANY in analysis.flags


def test_exempt_client_skips_identification_and_state_share_is_not_opaque() -> None:
    nodes = [entity(0, UboExemption.LISTED_ISSUER), entity(1, UboExemption.PUBLIC_BODY), person(0)]
    analysis = OwnershipGraph(nodes, [eq("E1", "E0", "80"), eq("P0", "E0", "20")]).analyse("E0")
    assert analysis.status is UboStatus.EXEMPT
    assert analysis.beneficial_owners == ()
    assert analysis.opaque_share == 0


def test_paths_explain_indirect_ownership() -> None:
    nodes = [entity(0), entity(1), entity(2), person(0)]
    edges = [eq("P0", "E1", "100"), eq("P0", "E2", "100"), eq("E1", "E0", "30"), eq("E2", "E0", "20")]
    bo = OwnershipGraph(nodes, edges).analyse("E0").beneficial_owners[0]
    assert [p.share for p in bo.paths] == [Fraction(3, 10), Fraction(1, 5)]
    assert bo.paths[0].nodes == ("P0", "E1", "E0")


@pytest.mark.parametrize(
    ("nodes", "edges", "message"),
    [
        ([entity(0)], [eq("E0", "E9", "10")], "не найден"),
        ([entity(0)], [eq("E0", "E0", "10")], "самим собой"),
        ([entity(0), person(0)], [Edge("P0", "E0", EdgeBasis.EQUITY, Fraction(0))], "больше 0"),
        ([entity(0), person(0)], [eq("E0", "P0", "10")], "не может иметь участников"),
        ([entity(0), person(0)], [Edge("E0", "P0", EdgeBasis.CONTROL)], "только над организацией"),
        ([entity(0), person(0)], [Edge("E0", "P0", EdgeBasis.EXECUTIVE_BODY)], "только у организации"),
        ([entity(0), person(0), person(1)], [eq("P0", "E0", "60"), eq("P1", "E0", "41")], "превышает 100"),
        (
            [person(0), person(1), person(2)],
            [Edge("P0", "P2", EdgeBasis.NOMINEE), Edge("P1", "P2", EdgeBasis.NOMINEE)],
            "несколько принципалов",
        ),
        (
            [person(0), person(1)],
            [Edge("P0", "P1", EdgeBasis.NOMINEE), Edge("P1", "P0", EdgeBasis.NOMINEE)],
            "замкнута",
        ),
        ([entity(0), entity(0)], [], "дважды"),
    ],
)
def test_invalid_structures(nodes: list[Node], edges: list[Edge], message: str) -> None:
    with pytest.raises(OwnershipError, match=message):
        OwnershipGraph(nodes, edges)


def test_entity_cannot_be_its_own_nominee_owner() -> None:
    with pytest.raises(OwnershipError, match="самой себе"):
        OwnershipGraph([entity(0), entity(1)], [Edge("E0", "E1", EdgeBasis.NOMINEE), eq("E1", "E0", "10")])


def test_unknown_target() -> None:
    graph = OwnershipGraph([entity(0)], [])
    with pytest.raises(OwnershipError):
        graph.analyse("E9")
    with pytest.raises(OwnershipError):
        graph.integrated_ownership("E9")
