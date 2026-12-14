"""Builds the customers use cases on the request session."""

from typing import Annotated

from fastapi import Depends
from sqlalchemy.orm import Session

from app.modules.audit.infrastructure.composition import build_audit_trail
from app.modules.customers.application.use_cases import CreateCustomer, GetCustomer, ListCustomers, UpdateCustomer
from app.modules.customers.infrastructure.repository import SqlAlchemyCustomerRepository
from app.shared.infrastructure.database import get_session
from app.shared.infrastructure.unit_of_work import SqlAlchemyUnitOfWork

SessionDep = Annotated[Session, Depends(get_session)]


def get_list_customers(session: SessionDep) -> ListCustomers:
    return ListCustomers(SqlAlchemyCustomerRepository(session))


def get_get_customer(session: SessionDep) -> GetCustomer:
    return GetCustomer(SqlAlchemyCustomerRepository(session))


def get_create_customer(session: SessionDep) -> CreateCustomer:
    return CreateCustomer(
        SqlAlchemyUnitOfWork(session), SqlAlchemyCustomerRepository(session), build_audit_trail(session)
    )


def get_update_customer(session: SessionDep) -> UpdateCustomer:
    return UpdateCustomer(
        SqlAlchemyUnitOfWork(session), SqlAlchemyCustomerRepository(session), build_audit_trail(session)
    )
