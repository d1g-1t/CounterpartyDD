from datetime import date
from uuid import uuid4

import pytest

from counterparty_dd.core.security import (
    ACCESS,
    REFRESH,
    chain_hash,
    hash_password,
    issue_token,
    read_token,
    sha256_hex,
    verify_password,
)
from counterparty_dd.domain.enums import ListKind, UserRole
from counterparty_dd.domain.errors import AuthError
from counterparty_dd.domain.screening import ListEntry, Subject, confidence, screen

SECRET = "unit-secret-0123456789abcdef0123456789"


def test_tokens_are_bound_to_purpose_and_secret() -> None:
    token = issue_token(SECRET, uuid4(), uuid4(), UserRole.ANALYST, ACCESS, 60)
    assert token.startswith("v4.local.")
    assert read_token(SECRET, token, ACCESS)["role"] == "ANALYST"
    with pytest.raises(AuthError):
        read_token(SECRET, token, REFRESH)
    with pytest.raises(AuthError):
        read_token(SECRET + "x", token, ACCESS)


def test_expired_token_is_rejected() -> None:
    token = issue_token(SECRET, uuid4(), uuid4(), UserRole.ADMIN, ACCESS, -10)
    with pytest.raises(AuthError):
        read_token(SECRET, token, ACCESS)


def test_passwords_and_hashes() -> None:
    hashed = hash_password("пароль")
    assert verify_password("пароль", hashed)
    assert not verify_password("другой", hashed)
    assert chain_hash(SECRET, "0", {"a": 1}) != chain_hash(SECRET, "1", {"a": 1})
    assert sha256_hex({"b": 1, "a": 2}) == sha256_hex({"a": 2, "b": 1})


def test_identifier_match_beats_different_spelling() -> None:
    subject = Subject("s1", "COUNTERPARTY", "ООО Альфа Логистик", inn="7701000006")
    entry = ListEntry("e1", "Перечень (демо)", ListKind.TERRORISM_EXTREMISM, "Alpha Logistics", inn="7701000006")
    match = screen([subject], [entry], 0.9)[0]
    assert match.score == 1.0
    assert match.explanation["signals"]["identifier_match"] is True


def test_birth_date_mismatch_halves_score_and_threshold_filters() -> None:
    subject = Subject("p1", "PERSON", "Петров Иван Сергеевич", birth_date=date(1980, 1, 1))
    same = ListEntry("e1", "Реестр (демо)", ListKind.DISQUALIFIED, "Петров Иван Сергеевич", birth_date=date(1980, 1, 1))
    other = ListEntry(
        "e2", "Реестр (демо)", ListKind.DISQUALIFIED, "Петров Иван Сергеевич", birth_date=date(1990, 5, 5)
    )
    matches = screen([subject], [same, other], 0.4)
    assert [m.entry.id for m in matches] == ["e1", "e2"]
    assert matches[1].score == 0.5
    assert screen([subject], [other], 0.75) == []
    assert matches[0].explanation["confidence"] == "HIGH"


def test_confidence_bands() -> None:
    assert [confidence(s) for s in (0.9, 0.7, 0.5)] == ["HIGH", "MEDIUM", "LOW"]
