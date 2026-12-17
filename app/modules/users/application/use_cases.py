"""Use cases of the users module. Only an admin reaches the ones that change data."""

from collections.abc import Collection
from dataclasses import dataclass
from uuid import UUID, uuid4

from app.modules.audit.application.audit_trail import AuditTrail
from app.modules.audit.domain.audit import AuditAction
from app.modules.users.domain.errors import (
    LastActiveAdminError,
    OwnAccountDeleteError,
    UserHasActivityError,
    UserNotFoundError,
)
from app.modules.users.domain.ports import PasswordHasher, UserRepository
from app.modules.users.domain.user import (
    AUDIT_ENTITY,
    AUDIT_SECRET_FIELDS,
    Role,
    User,
    normalize_email,
    normalize_name,
    removes_an_active_admin,
    validate_password,
)
from app.shared.application.unit_of_work import UnitOfWork
from app.shared.domain.clock import Clock, utc_now
from app.shared.domain.pagination import Page


@dataclass(frozen=True)
class CreateUserCommand:
    name: str
    email: str
    password: str
    role: Role
    is_active: bool = True


@dataclass(frozen=True)
class UpdateUserCommand:
    """`None` leaves a field as it is."""

    name: str | None = None
    email: str | None = None
    role: Role | None = None
    is_active: bool | None = None
    password: str | None = None


def _new_user(command: CreateUserCommand, hasher: PasswordHasher, clock: Clock) -> User:
    return User(
        id=uuid4(),
        name=normalize_name(command.name),
        email=normalize_email(command.email),
        password_hash=hasher.hash(validate_password(command.password)),
        role=command.role,
        is_active=command.is_active,
        session_version=1,
        created_at=clock(),
    )


class CreateUser:
    def __init__(
        self, uow: UnitOfWork, users: UserRepository, hasher: PasswordHasher, audit: AuditTrail, clock: Clock = utc_now
    ) -> None:
        self._uow = uow
        self._users = users
        self._hasher = hasher
        self._audit = audit
        self._clock = clock

    def __call__(self, actor_id: UUID, command: CreateUserCommand) -> User:
        user = _new_user(command, self._hasher, self._clock)
        with self._uow:
            self._users.add(user)
            self._audit.record(
                actor_id=actor_id,
                action=AuditAction.CREATE,
                entity_type=AUDIT_ENTITY,
                entity_id=user.id,
                after=user.audit_snapshot(),
                secret_fields=AUDIT_SECRET_FIELDS,
            )
            self._uow.commit()
        return user


class ListUsers:
    def __init__(self, users: UserRepository) -> None:
        self._users = users

    def __call__(self, *, limit: int, after: UUID | None) -> Page[User]:
        return self._users.search(limit, after)


class GetUser:
    def __init__(self, users: UserRepository) -> None:
        self._users = users

    def __call__(self, user_id: UUID) -> User:
        user = self._users.get(user_id)
        if user is None:
            raise UserNotFoundError
        return user


class UpdateUser:
    def __init__(self, uow: UnitOfWork, users: UserRepository, hasher: PasswordHasher, audit: AuditTrail) -> None:
        self._uow = uow
        self._users = users
        self._hasher = hasher
        self._audit = audit

    def __call__(self, actor_id: UUID, user_id: UUID, command: UpdateUserCommand) -> User:
        name = None if command.name is None else normalize_name(command.name)
        email = None if command.email is None else normalize_email(command.email)
        password_hash = None if command.password is None else self._hasher.hash(validate_password(command.password))
        with self._uow:
            self._users.serialize_changes()
            current = self._users.get_for_update(user_id)
            if current is None:
                raise UserNotFoundError
            changed = current.with_changes(
                name=name, email=email, role=command.role, is_active=command.is_active, password_hash=password_hash
            )
            if removes_an_active_admin(current, changed) and self._users.count_other_active_admins(user_id) == 0:
                raise LastActiveAdminError
            if changed != current:
                self._users.update(changed)
                self._audit.record(
                    actor_id=actor_id,
                    action=AuditAction.UPDATE,
                    entity_type=AUDIT_ENTITY,
                    entity_id=user_id,
                    before=current.audit_snapshot(),
                    after=changed.audit_snapshot(),
                    secret_fields=AUDIT_SECRET_FIELDS,
                )
                self._uow.commit()
        return changed


class DeleteUser:
    """Delete a user that never did anything; one with recorded activity can only be deactivated."""

    def __init__(self, uow: UnitOfWork, users: UserRepository, audit: AuditTrail) -> None:
        self._uow = uow
        self._users = users
        self._audit = audit

    def __call__(self, actor_id: UUID, user_id: UUID) -> None:
        with self._uow:
            self._users.serialize_changes()
            user = self._users.get_for_update(user_id)
            if user is None:
                raise UserNotFoundError
            if removes_an_active_admin(user, None) and self._users.count_other_active_admins(user_id) == 0:
                raise LastActiveAdminError
            if actor_id == user_id:
                # The delete is audited with the actor, who would no longer exist.
                raise OwnAccountDeleteError
            if self._audit.has_activity(user_id):
                raise UserHasActivityError
            self._users.delete(user_id)
            self._audit.record(
                actor_id=actor_id,
                action=AuditAction.DELETE,
                entity_type=AUDIT_ENTITY,
                entity_id=user_id,
                before=user.audit_snapshot(),
                secret_fields=AUDIT_SECRET_FIELDS,
            )
            self._uow.commit()


class SeedAdmin:
    """Create the first admin from the command line. Does nothing when the email already exists."""

    def __init__(self, uow: UnitOfWork, users: UserRepository, hasher: PasswordHasher, clock: Clock = utc_now) -> None:
        self._uow = uow
        self._users = users
        self._hasher = hasher
        self._clock = clock

    def __call__(self, *, name: str, email: str, password: str) -> User | None:
        command = CreateUserCommand(name=name, email=email, password=password, role=Role.ADMIN)
        with self._uow:
            if self._users.get_by_email(normalize_email(email)) is not None:
                return None
            user = _new_user(command, self._hasher, self._clock)
            self._users.add(user)
            self._uow.commit()
        return user


class UserLookup:
    """Read access other modules use to identify a user (auth for sessions, orders and audit for names)."""

    def __init__(self, users: UserRepository) -> None:
        self._users = users

    def find_by_id(self, user_id: UUID) -> User | None:
        return self._users.get(user_id)

    def find_by_email(self, email: str) -> User | None:
        return self._users.get_by_email(email)

    def find_many(self, user_ids: Collection[UUID]) -> list[User]:
        """The users with those ids, active or not, in no particular order."""
        return self._users.get_many(user_ids)
