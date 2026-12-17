from collections.abc import Collection
from datetime import UTC
from uuid import UUID

from sqlalchemy import Select, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.modules.users.domain.errors import EmailAlreadyInUseError, UserHasActivityError
from app.modules.users.domain.user import Role, User
from app.modules.users.infrastructure.models import UserModel
from app.shared.domain.pagination import Page
from app.shared.infrastructure.paging import read_page

_EMAIL_CONSTRAINT = "uq_users_email"


def _to_domain(model: UserModel) -> User:
    return User(
        id=model.id,
        name=model.name,
        email=model.email,
        password_hash=model.password_hash,
        role=Role(model.role),
        is_active=model.is_active,
        session_version=model.session_version,
        created_at=model.created_at.astimezone(UTC),
    )


def _violated_constraint(error: IntegrityError) -> str | None:
    diagnostics = getattr(error.orig, "diag", None)
    return getattr(diagnostics, "constraint_name", None)


class SqlAlchemyUserRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def _one(self, statement: Select[UserModel]) -> UserModel | None:
        # Always read the row again: another request may have changed it since this session saw it.
        return self._session.scalars(statement.execution_options(populate_existing=True)).one_or_none()

    def _flush(self) -> None:
        try:
            self._session.flush()
        except IntegrityError as error:
            if _violated_constraint(error) == _EMAIL_CONSTRAINT:
                raise EmailAlreadyInUseError from error
            raise

    def add(self, user: User) -> None:
        self._session.add(
            UserModel(
                id=user.id,
                name=user.name,
                email=user.email,
                password_hash=user.password_hash,
                role=user.role.value,
                is_active=user.is_active,
                session_version=user.session_version,
                created_at=user.created_at,
            )
        )
        self._flush()

    def update(self, user: User) -> None:
        model = self._one(select(UserModel).where(UserModel.id == user.id))
        assert model is not None, "update() is called for a user that was just read"
        model.name = user.name
        model.email = user.email
        model.password_hash = user.password_hash
        model.role = user.role.value
        model.is_active = user.is_active
        model.session_version = user.session_version
        self._flush()

    def serialize_changes(self) -> None:
        self._session.execute(select(func.pg_advisory_xact_lock(func.hashtextextended("users:changes", 0))))

    def get(self, user_id: UUID) -> User | None:
        model = self._one(select(UserModel).where(UserModel.id == user_id))
        return _to_domain(model) if model else None

    def get_for_update(self, user_id: UUID) -> User | None:
        model = self._one(select(UserModel).where(UserModel.id == user_id).with_for_update())
        return _to_domain(model) if model else None

    def get_by_email(self, email: str) -> User | None:
        model = self._one(select(UserModel).where(UserModel.email == email))
        return _to_domain(model) if model else None

    def get_many(self, user_ids: Collection[UUID]) -> list[User]:
        if not user_ids:
            return []
        statement = select(UserModel).where(UserModel.id.in_(user_ids))
        return [
            _to_domain(model) for model in self._session.scalars(statement.execution_options(populate_existing=True))
        ]

    def search(self, limit: int, after: UUID | None) -> Page[User]:
        keys = (UserModel.created_at, UserModel.id)
        return read_page(self._session, UserModel, _to_domain, keys=keys, limit=limit, after=after)

    def delete(self, user_id: UUID) -> None:
        model = self._one(select(UserModel).where(UserModel.id == user_id))
        if model is None:
            return
        self._session.delete(model)
        try:
            self._session.flush()
        except IntegrityError as error:
            # Only the audit trail keeps a reference that blocks a delete; sessions go with the user.
            raise UserHasActivityError from error

    def count_other_active_admins(self, user_id: UUID) -> int:
        statement = (
            select(UserModel.id)
            .where(UserModel.role == Role.ADMIN.value, UserModel.is_active, UserModel.id != user_id)
            .with_for_update()
        )
        return len(self._session.scalars(statement).all())
