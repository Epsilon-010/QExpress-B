from dataclasses import replace
from uuid import uuid4

import pytest
from sqlalchemy import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.modules.audit.application.audit_trail import AuditTrail
from app.modules.audit.domain.audit import AuditEntry
from app.modules.audit.infrastructure.composition import build_audit_trail
from app.modules.audit.infrastructure.models import AuditLogModel
from app.modules.users.application.use_cases import CreateUser, CreateUserCommand, DeleteUser
from app.modules.users.domain.errors import EmailAlreadyInUseError, UserHasActivityError
from app.modules.users.domain.user import Role, User
from app.modules.users.infrastructure.models import UserModel
from app.modules.users.infrastructure.repository import SqlAlchemyUserRepository
from app.shared.domain.pagination import Page
from app.shared.infrastructure.security.passwords import get_password_hasher
from app.shared.infrastructure.unit_of_work import SqlAlchemyUnitOfWork
from tests.integration.modules.support import PASSWORD, count, store_user


def test_the_unique_index_is_what_rejects_a_duplicate_email(session: Session, admin: User) -> None:
    users = SqlAlchemyUserRepository(session)
    twin = replace(admin, id=uuid4())
    other = store_user(session, "staff1@example.com")

    with pytest.raises(EmailAlreadyInUseError):
        users.add(twin)
    session.rollback()
    with pytest.raises(EmailAlreadyInUseError):
        users.update(replace(other, email=admin.email))
    session.rollback()

    assert count(session, UserModel) == 2


def test_a_stored_user_round_trips_and_is_found_by_email(session: Session, admin: User) -> None:
    users = SqlAlchemyUserRepository(session)

    assert users.get(admin.id) == admin
    assert users.get_for_update(admin.id) == admin
    assert users.get_by_email(admin.email) == admin
    assert users.get(uuid4()) is None
    assert users.get_by_email("nobody@example.com") is None
    assert users.search(25, None) == Page([admin], 1)
    assert admin.created_at.utcoffset() is not None


def test_only_other_active_admins_are_counted(session: Session, admin: User) -> None:
    users = SqlAlchemyUserRepository(session)
    store_user(session, "admin2@example.com", Role.ADMIN)
    store_user(session, "admin3@example.com", Role.ADMIN, is_active=False)
    store_user(session, "staff1@example.com", Role.STAFF)

    assert users.count_other_active_admins(admin.id) == 1
    assert users.count_other_active_admins(uuid4()) == 2


def test_the_change_is_not_stored_when_its_audit_entry_cannot_be_written(
    session: Session, engine: Engine, admin: User
) -> None:
    class BrokenRecorder:
        def record(self, entry: AuditEntry) -> None:
            raise RuntimeError("audit storage is down")

        def has_activity(self, user_id: object) -> bool:
            return False

    broken = BrokenRecorder()
    create = CreateUser(
        SqlAlchemyUnitOfWork(session),
        SqlAlchemyUserRepository(session),
        get_password_hasher(),
        AuditTrail(broken, broken),
    )

    with pytest.raises(RuntimeError, match="audit storage is down"):
        create(
            admin.id, CreateUserCommand(name="Staff 1", email="staff1@example.com", password=PASSWORD, role=Role.STAFF)
        )

    with Session(engine) as another:
        assert count(another, UserModel) == 1
        assert count(another, AuditLogModel) == 0


def test_a_change_and_its_audit_entry_reach_the_database_together(
    session: Session, engine: Engine, admin: User
) -> None:
    create = CreateUser(
        SqlAlchemyUnitOfWork(session),
        SqlAlchemyUserRepository(session),
        get_password_hasher(),
        build_audit_trail(session),
    )

    with Session(engine) as another:
        user = create(
            admin.id, CreateUserCommand(name="Staff 1", email="staff1@example.com", password=PASSWORD, role=Role.STAFF)
        )
        assert another.get(UserModel, user.id) is not None
        assert count(another, AuditLogModel) == 1


def test_the_database_refuses_to_delete_a_user_that_is_the_actor_of_an_entry(session: Session, admin: User) -> None:
    second = store_user(session, "admin2@example.com", Role.ADMIN)
    trail = build_audit_trail(session)
    CreateUser(SqlAlchemyUnitOfWork(session), SqlAlchemyUserRepository(session), get_password_hasher(), trail)(
        second.id, CreateUserCommand(name="Staff 1", email="staff1@example.com", password=PASSWORD, role=Role.STAFF)
    )

    with pytest.raises(UserHasActivityError):
        SqlAlchemyUserRepository(session).delete(second.id)
    session.rollback()
    with pytest.raises(UserHasActivityError):
        DeleteUser(SqlAlchemyUnitOfWork(session), SqlAlchemyUserRepository(session), trail)(admin.id, second.id)

    assert SqlAlchemyUserRepository(session).get(second.id) == second


def test_the_database_rejects_a_role_outside_the_known_ones(session: Session, admin: User) -> None:
    session.add(UserModel(name="Other", email="other@example.com", password_hash="x", role="owner"))

    with pytest.raises(IntegrityError, match="ck_users_role"):
        session.flush()
    session.rollback()
