"""Use cases of the customers catalog. Admin and staff reach all of them."""

from collections.abc import Collection
from dataclasses import dataclass, replace
from uuid import UUID, uuid4

from app.modules.audit.application.audit_trail import AuditTrail
from app.modules.audit.domain.audit import AuditAction
from app.modules.customers.domain.customer import (
    AUDIT_ENTITY,
    Customer,
    CustomerSearch,
    normalize_address,
    normalize_name,
    normalize_postal_code,
    normalize_rfc,
)
from app.modules.customers.domain.errors import CustomerNotFoundError
from app.modules.customers.domain.ports import CustomerRepository
from app.shared.application.fields import changed, given
from app.shared.application.unit_of_work import UnitOfWork
from app.shared.domain.clock import Clock, utc_now
from app.shared.domain.pagination import Page
from app.shared.domain.phone import normalize_optional_phone


@dataclass(frozen=True)
class CreateCustomerCommand:
    name: str
    phone: str | None = None
    address: str | None = None
    postal_code: str | None = None
    rfc: str | None = None


@dataclass(frozen=True)
class UpdateCustomerCommand:
    """`None` leaves a field as it is; blank text clears any field but the name."""

    name: str | None = None
    phone: str | None = None
    address: str | None = None
    postal_code: str | None = None
    rfc: str | None = None


class CustomerRegistrar:
    """Registers a customer inside the transaction of whoever asks, who commits it with the rest of its work."""

    def __init__(self, customers: CustomerRepository, audit: AuditTrail, clock: Clock = utc_now) -> None:
        self._customers = customers
        self._audit = audit
        self._clock = clock

    def register(self, actor_id: UUID, command: CreateCustomerCommand) -> Customer:
        customer = Customer(
            id=uuid4(),
            name=normalize_name(command.name),
            phone=given(command.phone, normalize_optional_phone),
            address=given(command.address, normalize_address),
            postal_code=given(command.postal_code, normalize_postal_code),
            rfc=given(command.rfc, normalize_rfc),
            created_at=self._clock(),
        )
        self._customers.add(customer)
        self._audit.record(
            actor_id=actor_id,
            action=AuditAction.CREATE,
            entity_type=AUDIT_ENTITY,
            entity_id=customer.id,
            after=customer.audit_snapshot(),
        )
        return customer


class CreateCustomer:
    def __init__(
        self, uow: UnitOfWork, customers: CustomerRepository, audit: AuditTrail, clock: Clock = utc_now
    ) -> None:
        self._uow = uow
        self._registrar = CustomerRegistrar(customers, audit, clock)

    def __call__(self, actor_id: UUID, command: CreateCustomerCommand) -> Customer:
        with self._uow:
            customer = self._registrar.register(actor_id, command)
            self._uow.commit()
        return customer


class ListCustomers:
    def __init__(self, customers: CustomerRepository) -> None:
        self._customers = customers

    def __call__(self, *, q: str | None, limit: int, after: UUID | None) -> Page[Customer]:
        return self._customers.search(CustomerSearch.parse(q), limit, after)


class GetCustomer:
    def __init__(self, customers: CustomerRepository) -> None:
        self._customers = customers

    def __call__(self, customer_id: UUID) -> Customer:
        customer = self._customers.get(customer_id)
        if customer is None:
            raise CustomerNotFoundError
        return customer


class UpdateCustomer:
    def __init__(self, uow: UnitOfWork, customers: CustomerRepository, audit: AuditTrail) -> None:
        self._uow = uow
        self._customers = customers
        self._audit = audit

    def __call__(self, actor_id: UUID, customer_id: UUID, command: UpdateCustomerCommand) -> Customer:
        with self._uow:
            current = self._customers.get_for_update(customer_id)
            if current is None:
                raise CustomerNotFoundError
            updated = replace(
                current,
                name=changed(command.name, current.name, normalize_name),
                phone=changed(command.phone, current.phone, normalize_optional_phone),
                address=changed(command.address, current.address, normalize_address),
                postal_code=changed(command.postal_code, current.postal_code, normalize_postal_code),
                rfc=changed(command.rfc, current.rfc, normalize_rfc),
            )
            if updated != current:
                self._customers.update(updated)
                self._audit.record(
                    actor_id=actor_id,
                    action=AuditAction.UPDATE,
                    entity_type=AUDIT_ENTITY,
                    entity_id=customer_id,
                    before=current.audit_snapshot(),
                    after=updated.audit_snapshot(),
                )
                self._uow.commit()
        return updated


class CustomerLookup:
    """Read access other modules use to refer to a customer (vehicles for the owner, orders for the consumer)."""

    def __init__(self, customers: CustomerRepository) -> None:
        self._customers = customers

    def ensure_exists(self, customer_id: UUID) -> None:
        if self._customers.get(customer_id) is None:
            raise CustomerNotFoundError

    def find_many(self, customer_ids: Collection[UUID]) -> list[Customer]:
        return self._customers.get_many(customer_ids)

    def ids_named(self, text: str) -> list[UUID]:
        """The customers whose name contains the text; blank text names nobody."""
        name = text.strip()
        return self._customers.ids_named(name) if name else []
