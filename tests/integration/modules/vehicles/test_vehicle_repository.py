from dataclasses import replace
from uuid import uuid4

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.modules.vehicles.domain.errors import VinAlreadyRegisteredError
from app.modules.vehicles.domain.vehicle import VehicleSearch
from app.modules.vehicles.infrastructure.models import VehicleModel
from app.modules.vehicles.infrastructure.repository import SqlAlchemyVehicleRepository
from tests.integration.modules.support import count, store_customer, store_vehicle, stored_row

VIN = "3N1CN7AD5KL812345"


def test_a_stored_vehicle_round_trips(session: Session) -> None:
    vehicles = SqlAlchemyVehicleRepository(session)
    customer = store_customer(session)
    vehicle = store_vehicle(
        session, customer.id, type="sedan", color="red", plates="ABC1234", vin=VIN, engine_number="HR16-123456"
    )
    bare = store_vehicle(session, customer.id, model="Sentra")

    assert vehicles.get(vehicle.id) == vehicle
    assert vehicles.get_for_update(vehicle.id) == vehicle
    assert vehicles.get(bare.id) == bare
    assert vehicles.get(uuid4()) is None
    assert vehicles.get_for_update(uuid4()) is None
    assert vehicle.created_at.utcoffset() is not None


def test_an_update_saves_every_field_of_the_vehicle(session: Session) -> None:
    vehicles = SqlAlchemyVehicleRepository(session)
    first, second = store_customer(session), store_customer(session, "Customer 2")
    vehicle = store_vehicle(session, first.id, color="red", plates="ABC1234")
    changed = replace(
        vehicle,
        customer_id=second.id,
        brand="Ford",
        model="Ranger",
        type="pickup",
        color=None,
        plates="XYZ99",
        vin=VIN,
        engine_number="E-1",
    )

    vehicles.update(changed)
    session.commit()

    row = stored_row(session, VehicleModel, vehicle.id)
    assert row is not None
    assert (row.customer_id, row.brand, row.model, row.type, row.color, row.plates, row.vin, row.engine_number) == (
        second.id,
        "Ford",
        "Ranger",
        "pickup",
        None,
        "XYZ99",
        VIN,
        "E-1",
    )
    assert vehicles.get(vehicle.id) == changed


def test_the_unique_index_is_what_rejects_a_duplicate_vin(session: Session) -> None:
    vehicles = SqlAlchemyVehicleRepository(session)
    customer = store_customer(session)
    original = store_vehicle(session, customer.id, vin=VIN)
    other = store_vehicle(session, customer.id, model="Sentra")

    with pytest.raises(VinAlreadyRegisteredError):
        vehicles.add(replace(original, id=uuid4()))
    session.rollback()
    with pytest.raises(VinAlreadyRegisteredError):
        vehicles.update(replace(other, vin=VIN))
    session.rollback()

    assert count(session, VehicleModel) == 2
    assert vehicles.get(other.id) == other


def test_the_database_itself_refuses_a_second_row_with_the_same_vin(session: Session) -> None:
    customer = store_customer(session)
    store_vehicle(session, customer.id, vin=VIN)
    session.add(VehicleModel(customer_id=customer.id, brand="Nissan", model="Versa", vin=VIN))

    with pytest.raises(IntegrityError, match="uq_vehicles_vin"):
        session.flush()
    session.rollback()


def test_a_vehicle_must_belong_to_an_existing_customer(session: Session) -> None:
    session.add(VehicleModel(customer_id=uuid4(), brand="Nissan", model="Versa"))

    with pytest.raises(IntegrityError, match="fk_vehicles_customer_id_customers"):
        session.flush()
    session.rollback()


def test_a_search_filters_by_customer_and_text_pages_by_brand_and_model_and_counts_all_matches(
    session: Session,
) -> None:
    vehicles = SqlAlchemyVehicleRepository(session)
    first, second = store_customer(session), store_customer(session, "Customer 2")
    versa = store_vehicle(session, first.id, plates="ABC1234")
    sentra = store_vehicle(session, first.id, model="Sentra", vin=VIN)
    ranger = store_vehicle(session, second.id, brand="Ford", model="Ranger")

    everything = vehicles.search(None, None, 25, None)
    of_first = vehicles.search(first.id, None, 1, sentra.id)
    by_text = vehicles.search(None, VehicleSearch.parse("NISSAN"), 1, None)
    by_both_words = vehicles.search(None, VehicleSearch.parse("nissan sen"), 25, None)
    by_plates = vehicles.search(None, VehicleSearch.parse("abc-12 34"), 25, None)
    by_vin = vehicles.search(None, VehicleSearch.parse("kl812"), 25, None)
    other_customer = vehicles.search(second.id, VehicleSearch.parse("nissan"), 25, None)

    assert (everything.items, everything.total) == ([ranger, sentra, versa], 3)
    assert (of_first.items, of_first.total) == ([versa], 2)
    assert (by_text.items, by_text.total) == ([sentra], 2)
    assert (by_both_words.items, by_both_words.total) == ([sentra], 1)
    assert (by_plates.items, by_plates.total) == ([versa], 1)
    assert (by_vin.items, by_vin.total) == ([sentra], 1)
    assert (other_customer.items, other_customer.total) == ([], 0)


def test_several_vehicles_are_read_at_once_and_found_by_plates(session: Session) -> None:
    vehicles = SqlAlchemyVehicleRepository(session)
    customer = store_customer(session)
    versa = store_vehicle(session, customer.id, plates="ABC1234", vin=VIN)
    sentra = store_vehicle(session, customer.id, model="Sentra", plates="XYZ99")
    bare = store_vehicle(session, customer.id, model="March")

    assert sorted(vehicles.get_many([versa.id, bare.id, uuid4()]), key=lambda v: v.model) == [bare, versa]
    assert vehicles.get_many([]) == []
    assert vehicles.ids_with_plates("BC12") == [versa.id]
    assert vehicles.ids_with_plates("XYZ99") == [sentra.id]
    assert vehicles.ids_with_plates("KL812") == []
    assert vehicles.ids_with_plates("%") == []
