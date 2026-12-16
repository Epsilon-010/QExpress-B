from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest

from app.modules.customers.application.use_cases import CreateCustomerCommand, CustomerRegistrar
from app.modules.orders.application.opening import Reception
from app.modules.orders.application.receive_vehicle import ReceiveVehicle, ReceiveVehicleCommand
from app.modules.orders.application.use_cases import OrderDetail
from app.modules.orders.domain.errors import ReceptionRequestReusedError, VehicleOfAnotherCustomerError
from app.modules.vehicles.application.use_cases import NewVehicle, VehicleRegistrar
from tests.unit.modules.fakes import audit_trail
from tests.unit.modules.orders.test_order_use_cases import World

GUEST = CreateCustomerCommand(name="Guest 1", phone="5550001122")
CAR = NewVehicle(brand="Nissan", model="Versa")


def _receive(
    world: World,
    *,
    request_id: UUID | None = None,
    customer: UUID | CreateCustomerCommand = GUEST,
    vehicle: UUID | NewVehicle = CAR,
    reception: Reception | None = None,
    actor_id: UUID | None = None,
) -> OrderDetail:
    audit = audit_trail(world.log, world.clock)
    use_case = ReceiveVehicle(
        world.uow,
        world.orders,
        world.opening,
        CustomerRegistrar(world.customers, audit, world.clock),
        VehicleRegistrar(world.vehicles, world.customers, audit, world.clock),
        world.details,
    )
    command = ReceiveVehicleCommand(
        request_id=request_id or uuid4(), customer=customer, vehicle=vehicle, reception=reception or Reception()
    )
    return use_case(actor_id or world.advisor.id, command)


def test_everything_new_is_registered_in_one_commit() -> None:
    world = World()

    detail = _receive(world, reception=Reception(tower="T1"))

    assert world.uow.commits == 1
    assert (detail.customer.name, detail.vehicle.brand, detail.order.tower) == ("Guest 1", "Nissan", "T1")
    assert world.vehicles.rows[detail.order.vehicle_id].customer_id == detail.order.customer_id
    assert [entry.entity_type for entry in world.log.entries] == ["customer", "vehicle", "service_order"]


def test_registered_ones_are_taken_as_they_are() -> None:
    world = World()

    detail = _receive(world, customer=world.customer.id, vehicle=world.vehicle.id)

    assert (detail.order.customer_id, detail.order.vehicle_id) == (world.customer.id, world.vehicle.id)
    assert [entry.entity_type for entry in world.log.entries] == ["service_order"]


def test_a_vehicle_of_another_customer_is_refused_without_a_commit() -> None:
    world = World()

    with pytest.raises(VehicleOfAnotherCustomerError):
        _receive(world, vehicle=world.vehicle.id)

    assert world.uow.commits == 0


def test_a_repeated_request_answers_its_order_and_writes_nothing() -> None:
    world = World()
    request_id = uuid4()
    first = _receive(world, request_id=request_id)

    again = _receive(world, request_id=request_id)

    assert again.order.id == first.order.id
    assert (len(world.orders.rows), world.uow.commits, len(world.log.entries)) == (1, 1, 3)


def test_a_request_id_is_refused_with_any_other_data() -> None:
    world = World()
    request_id = uuid4()
    _receive(world, request_id=request_id)

    for other in (
        {"customer": CreateCustomerCommand(name="Guest 2", phone="5550001122")},
        {"vehicle": NewVehicle(brand="Nissan", model="March")},
        {"reception": Reception(received_at=datetime(2026, 12, 1, tzinfo=UTC))},
        {"actor_id": uuid4()},
    ):
        with pytest.raises(ReceptionRequestReusedError):
            _receive(world, request_id=request_id, **other)

    assert len(world.orders.rows) == 1
