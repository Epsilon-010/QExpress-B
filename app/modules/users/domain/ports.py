from collections.abc import Collection
from typing import Protocol
from uuid import UUID

from app.modules.users.domain.user import User
from app.shared.domain.pagination import Page


class UserRepository(Protocol):
    def add(self, user: User) -> None:
        """Insert the user. Raises `EmailAlreadyInUseError` when the email is taken."""

    def update(self, user: User) -> None:
        """Save every field of an existing user. Raises `EmailAlreadyInUseError` when the email is taken."""

    def serialize_changes(self) -> None:
        """Make user changes wait for each other until the transaction ends.

        The last-admin rule reads several rows; without one common lock two requests lock them
        in opposite order and one dies with a deadlock.
        """

    def get(self, user_id: UUID) -> User | None: ...

    def get_for_update(self, user_id: UUID) -> User | None:
        """Read the user and lock its row until the transaction ends."""

    def get_by_email(self, email: str) -> User | None: ...

    def get_many(self, user_ids: Collection[UUID]) -> list[User]:
        """The users that exist among those ids, active or not, in no particular order."""

    def search(self, limit: int, after: UUID | None) -> Page[User]:
        """One page of the users, the first registered first, after the one with the id `after`."""

    def delete(self, user_id: UUID) -> None:
        """Remove the user. Raises `UserHasActivityError` when its activity still references it."""

    def count_other_active_admins(self, user_id: UUID) -> int:
        """Count the active admins other than `user_id`, locking them until the transaction ends."""


class PasswordHasher(Protocol):
    def hash(self, password: str) -> str: ...
