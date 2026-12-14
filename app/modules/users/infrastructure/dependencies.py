"""Builds the users use cases on the request session."""

from typing import Annotated

from fastapi import Depends
from sqlalchemy.orm import Session

from app.modules.audit.infrastructure.composition import build_audit_trail
from app.modules.users.application.use_cases import CreateUser, DeleteUser, GetUser, ListUsers, UpdateUser
from app.modules.users.infrastructure.repository import SqlAlchemyUserRepository
from app.shared.infrastructure.database import get_session
from app.shared.infrastructure.security.passwords import get_password_hasher
from app.shared.infrastructure.unit_of_work import SqlAlchemyUnitOfWork

SessionDep = Annotated[Session, Depends(get_session)]


def get_list_users(session: SessionDep) -> ListUsers:
    return ListUsers(SqlAlchemyUserRepository(session))


def get_get_user(session: SessionDep) -> GetUser:
    return GetUser(SqlAlchemyUserRepository(session))


def get_create_user(session: SessionDep) -> CreateUser:
    return CreateUser(
        SqlAlchemyUnitOfWork(session),
        SqlAlchemyUserRepository(session),
        get_password_hasher(),
        build_audit_trail(session),
    )


def get_update_user(session: SessionDep) -> UpdateUser:
    return UpdateUser(
        SqlAlchemyUnitOfWork(session),
        SqlAlchemyUserRepository(session),
        get_password_hasher(),
        build_audit_trail(session),
    )


def get_delete_user(session: SessionDep) -> DeleteUser:
    return DeleteUser(SqlAlchemyUnitOfWork(session), SqlAlchemyUserRepository(session), build_audit_trail(session))
