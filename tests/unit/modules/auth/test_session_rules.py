import hashlib
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.modules.auth.domain.errors import ForbiddenError
from app.modules.auth.domain.session import (
    RefreshToken,
    account_key,
    client_key,
    ensure_role,
    hash_token,
    refresh_lifetime,
)
from app.modules.users.domain.user import Role

NOW = datetime(2026, 12, 14, 9, 0, tzinfo=UTC)


@given(st.text(min_size=1))
def test_a_token_is_stored_as_its_sha256_hex_digest(token: str) -> None:
    assert hash_token(token) == hashlib.sha256(token.encode()).hexdigest()
    assert len(hash_token(token)) == 64


def test_an_admin_session_lasts_seven_days_and_a_staff_session_twelve_hours() -> None:
    assert refresh_lifetime(Role.ADMIN) == timedelta(days=7)
    assert refresh_lifetime(Role.STAFF) == timedelta(hours=12)


def test_failed_logins_are_counted_per_client_and_per_account() -> None:
    assert client_key("203.0.113.5", "staff1@example.com") == "client:203.0.113.5:staff1@example.com"
    assert account_key("staff1@example.com") == "account:staff1@example.com"


def test_a_refresh_token_is_usable_until_it_expires_or_is_revoked() -> None:
    token = RefreshToken(
        id=uuid4(),
        user_id=uuid4(),
        family_id=uuid4(),
        token_hash="hash",
        session_version=1,
        expires_at=NOW + timedelta(hours=1),
    )

    assert token.is_usable(NOW) is True
    assert token.is_usable(NOW + timedelta(minutes=59, seconds=59)) is True
    assert token.is_usable(NOW + timedelta(hours=1)) is False
    assert replace(token, revoked_at=NOW).is_usable(NOW) is False
    assert (token.rotated_at, token.revoked_at) == (None, None)


def test_a_role_outside_the_allowed_ones_is_forbidden() -> None:
    ensure_role(Role.ADMIN, (Role.ADMIN,))
    ensure_role(Role.STAFF, (Role.ADMIN, Role.STAFF))
    with pytest.raises(ForbiddenError, match="You do not have permission to do this"):
        ensure_role(Role.STAFF, (Role.ADMIN,))
