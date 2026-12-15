"""Session rules: token lifetimes, how tokens are stored, login limits and role checks."""

import hashlib
from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

from app.modules.auth.domain.errors import ForbiddenError
from app.modules.users.domain.user import Role

_REFRESH_LIFETIMES = {Role.ADMIN: timedelta(days=7), Role.STAFF: timedelta(hours=12)}


@dataclass(frozen=True)
class AccessClaims:
    """`session_id` is the family of the refresh token the access token was issued with."""

    user_id: UUID
    role: Role
    session_version: int
    session_id: UUID


@dataclass(frozen=True)
class RefreshToken:
    """One link of a rotation chain. Every token issued from the same login shares `family_id`."""

    id: UUID
    user_id: UUID
    family_id: UUID
    token_hash: str
    session_version: int
    expires_at: datetime
    rotated_at: datetime | None = None
    revoked_at: datetime | None = None

    def is_usable(self, now: datetime) -> bool:
        return self.revoked_at is None and now < self.expires_at


@dataclass(frozen=True)
class LoginPolicy:
    max_failures_per_client: int
    max_failures_per_account: int
    max_failures_per_address: int
    window: timedelta


def hash_token(token: str) -> str:
    """Refresh tokens are random and long, so a plain SHA-256 is enough to store them safely."""
    return hashlib.sha256(token.encode()).hexdigest()


def refresh_lifetime(role: Role) -> timedelta:
    return _REFRESH_LIFETIMES[role]


def client_key(client_ip: str, email: str) -> str:
    return f"client:{client_ip}:{email}"


def address_key(client_ip: str) -> str:
    return f"address:{client_ip}"


def account_key(email: str) -> str:
    return f"account:{email}"


def ensure_role(role: Role, allowed: Collection[Role]) -> None:
    if role not in allowed:
        raise ForbiddenError
