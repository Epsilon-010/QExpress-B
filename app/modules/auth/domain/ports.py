from collections.abc import Iterable
from datetime import datetime
from typing import Protocol
from uuid import UUID

from app.modules.auth.domain.session import AccessClaims, RefreshToken
from app.modules.users.domain.user import User


class UserFinder(Protocol):
    def find_by_id(self, user_id: UUID) -> User | None: ...

    def find_by_email(self, email: str) -> User | None: ...


class PasswordVerifier(Protocol):
    def verify(self, password_hash: str | None, password: str) -> bool:
        """Check the password. With no hash it spends the same time and answers `False`."""


class AccessTokenCodec(Protocol):
    def encode(self, claims: AccessClaims, expires_at: datetime) -> str: ...

    def decode(self, token: str) -> AccessClaims | None:
        """Return the claims of a token that is authentic and not expired, otherwise `None`."""


class RefreshTokenRepository(Protocol):
    def add(self, token: RefreshToken) -> None: ...

    def get_by_hash_for_update(self, token_hash: str) -> RefreshToken | None:
        """Read the token and lock its row until the transaction ends."""

    def mark_rotated(self, token_id: UUID, at: datetime) -> None: ...

    def revoke_family(self, family_id: UUID, at: datetime) -> None: ...

    def is_family_open(self, family_id: UUID) -> bool:
        """Whether the session exists and was not closed by a logout or a reused token."""

    def delete_expired(self, now: datetime) -> None:
        """Forget tokens nobody can use any more, so the table does not grow forever."""


class LoginAttemptRepository(Protocol):
    def lock(self, keys: Iterable[str]) -> None:
        """Make attempts on these keys wait for each other until the transaction ends.

        Counting and recording a failure must be one step, or parallel attempts all pass the count.
        """

    def add(self, key: str, at: datetime) -> None: ...

    def delete_older_than(self, moment: datetime) -> None:
        """Forget attempts that fell out of the window, so the table does not grow forever."""

    def count_since(self, key: str, since: datetime) -> int: ...
