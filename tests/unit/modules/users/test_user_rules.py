import string
from dataclasses import replace
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.modules.users.domain.errors import InvalidEmailError, InvalidNameError, WeakPasswordError
from app.modules.users.domain.user import (
    MAX_PASSWORD_LENGTH,
    MIN_PASSWORD_LENGTH,
    Role,
    User,
    normalize_email,
    normalize_name,
    removes_an_active_admin,
    validate_password,
)

_label = st.text(string.ascii_letters + string.digits, min_size=1, max_size=10)
emails = st.builds(lambda local, host, tld: f"{local}@{host}.{tld}", _label, _label, _label)
padding = st.text(" \t\n", max_size=3)


def _user(**changes: object) -> User:
    user = User(
        id=uuid4(),
        name="Admin 1",
        email="admin1@example.com",
        password_hash="hash-1",
        role=Role.ADMIN,
        is_active=True,
        session_version=1,
        created_at=datetime(2026, 12, 14, tzinfo=UTC),
    )
    return replace(user, **changes)  # type: ignore[arg-type]  # test helper forwards known fields


@given(emails, padding, padding)
def test_an_email_is_stored_trimmed_and_lowercased(email: str, left: str, right: str) -> None:
    normalized = normalize_email(f"{left}{email.upper()}{right}")

    assert normalized == email.lower()
    assert normalize_email(normalized) == normalized


@pytest.mark.parametrize(
    "raw", ["", "   ", "no-at-sign", "two@@example.com", "a b@example.com", "x@nodot", "@example.com", "x@.com"]
)
def test_a_malformed_email_is_rejected(raw: str) -> None:
    with pytest.raises(InvalidEmailError, match="Invalid email"):
        normalize_email(raw)


def test_an_email_longer_than_254_characters_is_rejected() -> None:
    assert normalize_email("a" * 242 + "@example.com") == "a" * 242 + "@example.com"
    with pytest.raises(InvalidEmailError):
        normalize_email("a" * 243 + "@example.com")


@given(st.text(min_size=MIN_PASSWORD_LENGTH, max_size=MAX_PASSWORD_LENGTH))
def test_a_password_of_at_least_ten_characters_is_accepted_unchanged(password: str) -> None:
    assert validate_password(password) == password


@given(st.text(max_size=MIN_PASSWORD_LENGTH - 1))
def test_a_password_shorter_than_ten_characters_is_rejected(password: str) -> None:
    with pytest.raises(WeakPasswordError, match="at least 10 characters"):
        validate_password(password)


def test_a_password_longer_than_the_maximum_is_rejected() -> None:
    with pytest.raises(WeakPasswordError, match="at most 128 characters"):
        validate_password("x" * (MAX_PASSWORD_LENGTH + 1))


def test_a_name_is_trimmed_and_must_not_be_blank_or_too_long() -> None:
    assert normalize_name("  Staff 1 ") == "Staff 1"
    assert normalize_name("x" * 120) == "x" * 120
    for raw in ["", "   ", "x" * 121, "bad\x00name"]:
        with pytest.raises(InvalidNameError, match="Invalid name"):
            normalize_name(raw)


def test_changing_only_name_or_email_keeps_the_sessions_open() -> None:
    user = _user()

    changed = user.with_changes(name="Admin 2", email="admin2@example.com")

    assert (changed.name, changed.email, changed.session_version) == ("Admin 2", "admin2@example.com", 1)
    assert (changed.id, changed.created_at, changed.password_hash) == (user.id, user.created_at, "hash-1")


@pytest.mark.parametrize(
    "changes",
    [{"password_hash": "hash-2"}, {"role": Role.STAFF}, {"is_active": False}],
    ids=["password", "role", "is_active"],
)
def test_changing_password_role_or_active_flag_closes_the_sessions(changes: dict[str, object]) -> None:
    changed = _user().with_changes(**changes)  # type: ignore[arg-type]  # parametrized keyword arguments

    assert changed.session_version == 2
    assert {field: getattr(changed, field) for field in changes} == changes


def test_setting_role_and_active_flag_to_their_current_value_changes_nothing() -> None:
    user = _user()

    assert user.with_changes(role=Role.ADMIN, is_active=True) == user


def test_the_audit_snapshot_names_the_business_fields_and_carries_no_session_data() -> None:
    assert _user().audit_snapshot() == {
        "name": "Admin 1",
        "email": "admin1@example.com",
        "role": "admin",
        "is_active": True,
        "password": "hash-1",
    }


@pytest.mark.parametrize(
    ("before", "after", "expected"),
    [
        (_user(), None, True),
        (_user(), _user(is_active=False), True),
        (_user(), _user(role=Role.STAFF), True),
        (_user(), _user(name="Admin 2"), False),
        (_user(is_active=False), None, False),
        (_user(role=Role.STAFF), None, False),
        (_user(role=Role.STAFF), _user(role=Role.STAFF, is_active=False), False),
    ],
)
def test_an_active_admin_is_removed_by_deleting_deactivating_or_demoting_it(
    before: User, after: User | None, expected: bool
) -> None:
    assert removes_an_active_admin(before, after) is expected
