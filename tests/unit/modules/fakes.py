"""In-memory doubles for the ports, shared by the unit tests."""

from collections.abc import Iterable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import TracebackType
from typing import Self
from uuid import UUID

from app.modules.audit.application.audit_trail import AuditTrail
from app.modules.audit.domain.audit import AuditEntry
from app.modules.auth.domain.session import AccessClaims, RefreshToken
from app.modules.users.domain.errors import EmailAlreadyInUseError
from app.modules.users.domain.user import Role, User


class FixedClock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 14, 9, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, delta: timedelta) -> None:
        self.now += delta


class FakeUnitOfWork:
    def __init__(self) -> None:
        self.commits = 0

    def __enter__(self) -> Self:
        return self

    def __exit__(self, kind: type[BaseException] | None, error: BaseException | None, tb: TracebackType | None) -> None:
        return None

    def commit(self) -> None:
        self.commits += 1


class InMemoryUsers:
    def __init__(self) -> None:
        self.rows: dict[UUID, User] = {}

    def _ensure_email_is_free(self, user: User) -> None:
        if any(other.email == user.email and other.id != user.id for other in self.rows.values()):
            raise EmailAlreadyInUseError

    def add(self, user: User) -> None:
        self._ensure_email_is_free(user)
        self.rows[user.id] = user

    def update(self, user: User) -> None:
        self._ensure_email_is_free(user)
        self.rows[user.id] = user

    def get(self, user_id: UUID) -> User | None:
        return self.rows.get(user_id)

    def get_for_update(self, user_id: UUID) -> User | None:
        return self.rows.get(user_id)

    def get_by_email(self, email: str) -> User | None:
        return next((user for user in self.rows.values() if user.email == email), None)

    def list_all(self) -> list[User]:
        return list(self.rows.values())

    def delete(self, user_id: UUID) -> None:
        del self.rows[user_id]

    serialized = 0

    def serialize_changes(self) -> None:
        self.serialized += 1

    def count_other_active_admins(self, user_id: UUID) -> int:
        return sum(
            1 for user in self.rows.values() if user.id != user_id and user.is_active and user.role is Role.ADMIN
        )


class FakeHasher:
    """Readable stand-in for Argon2: every hash is different, like a salted one."""

    def __init__(self) -> None:
        self._count = 0
        self.verified: list[str | None] = []

    def hash(self, password: str) -> str:
        self._count += 1
        return f"hashed:{self._count}:{password}"

    def verify(self, password_hash: str | None, password: str) -> bool:
        self.verified.append(password_hash)
        return password_hash is not None and password_hash.split(":", 2)[2] == password


class InMemoryAuditLog:
    def __init__(self) -> None:
        self.entries: list[AuditEntry] = []

    def record(self, entry: AuditEntry) -> None:
        self.entries.append(entry)

    def has_activity(self, user_id: UUID) -> bool:
        return any(entry.user_id == user_id for entry in self.entries)


def audit_trail(log: InMemoryAuditLog, clock: FixedClock | None = None) -> AuditTrail:
    return AuditTrail(log, log, clock or FixedClock())


class InMemoryRefreshTokens:
    def __init__(self) -> None:
        self.rows: dict[UUID, RefreshToken] = {}

    def add(self, token: RefreshToken) -> None:
        self.rows[token.id] = token

    def get_by_hash_for_update(self, token_hash: str) -> RefreshToken | None:
        return next((token for token in self.rows.values() if token.token_hash == token_hash), None)

    def mark_rotated(self, token_id: UUID, at: datetime) -> None:
        self.rows[token_id] = replace(self.rows[token_id], rotated_at=at)

    def revoke_family(self, family_id: UUID, at: datetime) -> None:
        for token in self.rows.values():
            if token.family_id == family_id and token.revoked_at is None:
                self.rows[token.id] = replace(token, revoked_at=at)


class InMemoryLoginAttempts:
    def __init__(self) -> None:
        self.rows: list[tuple[str, datetime]] = []

    def add(self, key: str, at: datetime) -> None:
        self.rows.append((key, at))

    def lock(self, keys: Iterable[str]) -> None:
        self.locked = [*getattr(self, "locked", []), sorted(keys)]

    def delete_older_than(self, moment: datetime) -> None:
        self.rows = [(key, at) for key, at in self.rows if at >= moment]

    def count_since(self, key: str, since: datetime) -> int:
        return sum(1 for row_key, at in self.rows if row_key == key and at >= since)


class FakeCodec:
    def __init__(self) -> None:
        self.issued: dict[str, tuple[AccessClaims, datetime]] = {}

    def encode(self, claims: AccessClaims, expires_at: datetime) -> str:
        token = f"access-{len(self.issued) + 1}"
        self.issued[token] = (claims, expires_at)
        return token

    def decode(self, token: str) -> AccessClaims | None:
        issued = self.issued.get(token)
        return issued[0] if issued else None
