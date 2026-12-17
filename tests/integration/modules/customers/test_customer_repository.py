from dataclasses import replace
from uuid import uuid4

import pytest
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.modules.audit.application.audit_trail import AuditTrail
from app.modules.audit.domain.audit import AuditEntry
from app.modules.audit.infrastructure.composition import build_audit_trail
from app.modules.audit.infrastructure.models import AuditLogModel
from app.modules.customers.application.use_cases import CreateCustomer, CreateCustomerCommand
from app.modules.customers.domain.customer import CustomerSearch
from app.modules.customers.infrastructure.models import CustomerModel
from app.modules.customers.infrastructure.repository import SqlAlchemyCustomerRepository
from app.modules.users.domain.user import User
from app.shared.infrastructure.unit_of_work import SqlAlchemyUnitOfWork
from tests.integration.modules.support import count, store_customer, stored_row

COMMAND = CreateCustomerCommand(name="Customer 1", phone="5551234567")


def test_a_stored_customer_round_trips(session: Session) -> None:
    customers = SqlAlchemyCustomerRepository(session)
    customer = store_customer(session, address="1 Main Street", postal_code="01000", rfc="XAXX010101000")
    bare = store_customer(session, "Customer 2")

    assert customers.get(customer.id) == customer
    assert customers.get_for_update(customer.id) == customer
    assert customers.get(bare.id) == bare
    assert customers.get(uuid4()) is None
    assert customers.get_for_update(uuid4()) is None
    assert customer.created_at.utcoffset() is not None


def test_an_update_saves_every_field_of_the_customer(session: Session) -> None:
    customers = SqlAlchemyCustomerRepository(session)
    customer = store_customer(session, address="1 Main Street", postal_code="01000")
    changed = replace(
        customer, name="Customer 9", phone="555 999 0000", address=None, postal_code="02000", rfc="XAXX010101000"
    )

    customers.update(changed)
    session.commit()

    row = stored_row(session, CustomerModel, customer.id)
    assert row is not None
    assert (row.name, row.phone, row.address, row.postal_code, row.rfc) == (
        "Customer 9",
        "555 999 0000",
        None,
        "02000",
        "XAXX010101000",
    )
    assert customers.get(customer.id) == changed


def test_a_search_pages_the_matches_by_name_and_counts_all_of_them(session: Session) -> None:
    customers = SqlAlchemyCustomerRepository(session)
    third = store_customer(session, "Customer 3")
    first = store_customer(session, "customer 1", phone="555 000 1111")
    second = store_customer(session, "Customer 2", rfc="XAXX010101000")
    other = store_customer(session, "Other")

    everything = customers.search(None, 25, None)
    page = customers.search(CustomerSearch.parse("CUSTOMER"), 2, first.id)
    by_phone = customers.search(CustomerSearch.parse("(555) 000"), 25, None)
    by_rfc = customers.search(CustomerSearch.parse("xaxx"), 25, None)

    assert (everything.items, everything.total) == ([first, second, third, other], 4)
    assert (page.items, page.total) == ([second, third], 3)
    assert (by_phone.items, by_phone.total) == ([first], 1)
    assert (by_rfc.items, by_rfc.total) == ([second], 1)


def test_the_customer_is_not_stored_when_its_audit_entry_cannot_be_written(
    session: Session, engine: Engine, admin: User
) -> None:
    class BrokenRecorder:
        def record(self, entry: AuditEntry) -> None:
            raise RuntimeError("audit storage is down")

        def has_activity(self, user_id: object) -> bool:
            return False

    broken = BrokenRecorder()
    create = CreateCustomer(
        SqlAlchemyUnitOfWork(session), SqlAlchemyCustomerRepository(session), AuditTrail(broken, broken)
    )

    with pytest.raises(RuntimeError, match="audit storage is down"):
        create(admin.id, COMMAND)

    with Session(engine) as another:
        assert count(another, CustomerModel) == 0
        assert count(another, AuditLogModel) == 0


def test_a_customer_and_its_audit_entry_reach_the_database_together(
    session: Session, engine: Engine, admin: User
) -> None:
    create = CreateCustomer(
        SqlAlchemyUnitOfWork(session), SqlAlchemyCustomerRepository(session), build_audit_trail(session)
    )

    with Session(engine) as another:
        customer = create(admin.id, COMMAND)
        assert another.get(CustomerModel, customer.id) is not None
        assert count(another, AuditLogModel) == 1


def test_several_customers_are_read_at_once_and_found_by_name(session: Session) -> None:
    customers = SqlAlchemyCustomerRepository(session)
    first = store_customer(session, "Customer 1", phone="555 000 1111", rfc="XAXX010101000")
    second = store_customer(session, "customer 2")
    other = store_customer(session, "100% Other_")

    assert sorted(customers.get_many([first.id, other.id, uuid4()]), key=lambda c: c.name) == [other, first]
    assert customers.get_many([]) == []
    assert set(customers.ids_named("CUSTOMER")) == {first.id, second.id}
    assert customers.ids_named("0% other_") == [other.id]
    assert customers.ids_named("%") == [other.id]
    assert customers.ids_named("0001111") == []
    assert customers.ids_named("XAXX") == []
