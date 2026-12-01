from collections.abc import Callable

import pytest
from hypothesis import given
from hypothesis import strategies as st

from counterparty_dd.domain.identifiers import complete_inn, complete_ogrn, is_valid_inn, is_valid_ogrn, is_valid_ogrnip
from counterparty_dd.domain.names import normalize, similarity


@given(st.text(alphabet="0123456789", min_size=9, max_size=9))
def test_completed_legal_entity_inn_is_valid(prefix: str) -> None:
    assert is_valid_inn(complete_inn(prefix))


@given(st.text(alphabet="0123456789", min_size=10, max_size=10))
def test_completed_individual_inn_is_valid(prefix: str) -> None:
    assert is_valid_inn(complete_inn(prefix))


@given(st.text(alphabet="0123456789", min_size=9, max_size=9), st.integers(0, 9))
def test_wrong_control_digit_is_rejected(prefix: str, shift: int) -> None:
    inn = complete_inn(prefix)
    broken = inn[:-1] + str((int(inn[-1]) + 1 + shift % 9) % 10)
    assert not is_valid_inn(broken)


@given(st.text(alphabet="0123456789", min_size=12, max_size=12))
def test_completed_ogrn_is_valid(prefix: str) -> None:
    assert is_valid_ogrn(complete_ogrn(prefix))


@given(st.text(alphabet="0123456789", min_size=14, max_size=14))
def test_completed_ogrnip_is_valid(prefix: str) -> None:
    assert is_valid_ogrnip(complete_ogrnip := complete_ogrn(prefix))
    assert not is_valid_ogrn(complete_ogrnip)


def test_known_identifiers_and_malformed_input() -> None:
    assert is_valid_inn("7707083893")
    assert is_valid_ogrn("1027700132195")
    assert not is_valid_inn("77070838")
    assert not is_valid_inn("77070838xx")
    assert not is_valid_ogrnip("1027700132195")


@pytest.mark.parametrize("func", [complete_inn, complete_ogrn])
def test_completion_rejects_wrong_length(func: Callable[[str], str]) -> None:
    with pytest.raises(ValueError, match="Префикс"):
        func("123")


names = st.text(alphabet='АБВГДЕЖЗИКЛМНОПРСТУФХЦЧШЩЭЮЯабвгдежзиклмнопрстуфхцчшщэюя ABCDEFXYZ-«»"', max_size=40)


@given(names)
def test_normalize_is_idempotent(name: str) -> None:
    assert normalize(normalize(name)) == normalize(name)


@given(names, names)
def test_similarity_is_symmetric_and_bounded(a: str, b: str) -> None:
    assert similarity(a, b) == similarity(b, a)
    assert 0.0 <= similarity(a, b) <= 1.0


@given(names)
def test_similarity_with_itself_is_one_for_non_empty(name: str) -> None:
    if normalize(name):
        assert similarity(name, name) == 1.0


def test_cyrillic_and_latin_spelling_match_and_legal_forms_are_ignored() -> None:
    assert normalize("ООО «Ромашка-Трейд»") == "ROMASHKA TREID"
    assert similarity("ООО Ромашка Трейд", "Romashka Treid LLC") == 1.0
    assert similarity("Иванов Пётр", "Petr Ivanov") == 1.0
    assert similarity("", "x") == 0.0
