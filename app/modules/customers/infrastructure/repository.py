from collections.abc import Collection
from datetime import UTC
from uuid import UUID

from sqlalchemy import ColumnElement, Select, func, or_, select
from sqlalchemy.orm import Session

from app.modules.customers.domain.customer import Customer, CustomerSearch
from app.modules.customers.infrastructure.models import CustomerModel
from app.shared.domain.pagination import Page


def _to_domain(model: CustomerModel) -> Customer:
    return Customer(
        id=model.id,
        name=model.name,
        phone=model.phone,
        address=model.address,
        postal_code=model.postal_code,
        rfc=model.rfc,
        created_at=model.created_at.astimezone(UTC),
    )


def _matches(criteria: CustomerSearch) -> ColumnElement[bool]:
    """The SQL form of `CustomerSearch.matches`."""
    clauses = [
        CustomerModel.name.icontains(criteria.text, autoescape=True),
        CustomerModel.rfc.icontains(criteria.text, autoescape=True),
    ]
    if criteria.digits is not None:
        clauses.append(func.regexp_replace(CustomerModel.phone, "[^0-9]", "", "g").contains(criteria.digits))
    return or_(*clauses)


class SqlAlchemyCustomerRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def _one(self, statement: Select[CustomerModel]) -> CustomerModel | None:
        # Always read the row again: another request may have changed it since this session saw it.
        return self._session.scalars(statement.execution_options(populate_existing=True)).one_or_none()

    def add(self, customer: Customer) -> None:
        self._session.add(
            CustomerModel(
                id=customer.id,
                name=customer.name,
                phone=customer.phone,
                address=customer.address,
                postal_code=customer.postal_code,
                rfc=customer.rfc,
                created_at=customer.created_at,
            )
        )
        self._session.flush()

    def update(self, customer: Customer) -> None:
        model = self._one(select(CustomerModel).where(CustomerModel.id == customer.id))
        assert model is not None, "update() is called for a customer that was just read"
        model.name = customer.name
        model.phone = customer.phone
        model.address = customer.address
        model.postal_code = customer.postal_code
        model.rfc = customer.rfc
        self._session.flush()

    def get(self, customer_id: UUID) -> Customer | None:
        model = self._one(select(CustomerModel).where(CustomerModel.id == customer_id))
        return _to_domain(model) if model else None

    def get_for_update(self, customer_id: UUID) -> Customer | None:
        model = self._one(select(CustomerModel).where(CustomerModel.id == customer_id).with_for_update())
        return _to_domain(model) if model else None

    def get_many(self, customer_ids: Collection[UUID]) -> list[Customer]:
        if not customer_ids:
            return []
        statement = select(CustomerModel).where(CustomerModel.id.in_(customer_ids))
        return [
            _to_domain(model) for model in self._session.scalars(statement.execution_options(populate_existing=True))
        ]

    def ids_named(self, text: str) -> list[UUID]:
        return list(
            self._session.scalars(select(CustomerModel.id).where(CustomerModel.name.icontains(text, autoescape=True)))
        )

    def search(self, criteria: CustomerSearch | None, limit: int, offset: int) -> Page[Customer]:
        conditions = [] if criteria is None else [_matches(criteria)]
        total = self._session.scalar(select(func.count()).select_from(CustomerModel).where(*conditions)) or 0
        statement = (
            select(CustomerModel)
            .where(*conditions)
            .order_by(func.lower(CustomerModel.name), CustomerModel.id)
            .limit(limit)
            .offset(offset)
        )
        rows = self._session.scalars(statement.execution_options(populate_existing=True))
        return Page(items=[_to_domain(model) for model in rows], total=total)
