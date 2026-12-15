"""When a vehicle was received: never in the future, and correctable while the rest of the order still fits."""

from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.orders.infrastructure.models import OrderStatusHistoryModel, ServiceOrderModel
from app.modules.users.domain.user import User
from app.modules.vehicles.domain.vehicle import Vehicle
from tests.integration.modules.orders.test_status_payments_api import (
    DAY,
    ORDERS,
    T0,
    _cancel,
    _notify,
    _ok,
    _order,
    _pay,
    _reach,
    _read,
    _refused,
    _status,
)
from tests.integration.modules.support import audit_rows, audit_summary, count, stored_row
from tests.unit.modules.fakes import FixedClock

HOUR = timedelta(hours=1)
SECOND = timedelta(seconds=1)
IN_THE_FUTURE = "The reception date cannot be in the future"
AFTER_PROMISED = "The promised date cannot be before the reception"
AFTER_STATUS = "The reception date cannot be after the first change of status"
AFTER_NOTICE = "The reception date cannot be after the first notice to the customer"
FAR_PAYMENT = "The payment date cannot be more than 30 days before the reception"


def _z(moment: datetime) -> str:
    return moment.isoformat().replace("+00:00", "Z")


def _steps(session: Session) -> list[tuple[str, datetime]]:
    session.rollback()
    rows = session.scalars(select(OrderStatusHistoryModel).order_by(OrderStatusHistoryModel.changed_at))
    return [(row.to_status, row.changed_at) for row in rows.all()]


@pytest.mark.usefixtures("clock")
def test_a_vehicle_cannot_be_received_in_the_future(
    admin_client: TestClient, vehicle: Vehicle, session: Session
) -> None:
    body = {"customer_id": str(vehicle.customer_id), "vehicle_id": str(vehicle.id)}

    late = admin_client.post(ORDERS, json=body | {"received_at": _z(T0 + SECOND)})

    assert _refused(late, IN_THE_FUTURE)
    assert (count(session, ServiceOrderModel), len(audit_rows(session))) == (0, 0)
    assert _order(admin_client, vehicle, received_at=_z(T0))["received_at"] == _z(T0)


def test_the_reception_is_corrected_with_the_first_step_of_the_timeline_and_audited(
    admin_client: TestClient, admin: User, vehicle: Vehicle, session: Session, clock: FixedClock
) -> None:
    order = _order(admin_client, vehicle)
    clock.advance(HOUR)
    before = _reach(admin_client, order["id"], "diagnosing")
    entries = len(audit_rows(session))
    earlier = T0 - 2 * DAY

    after = _ok(admin_client.patch(f"{ORDERS}/{order['id']}", json={"received_at": "2026-12-12T03:00:00-06:00"}))

    first, second = before["status_history"]
    assert after == before | {
        "received_at": _z(earlier),
        "status_history": [first | {"changed_at": _z(earlier)}, second],
    }
    assert _read(admin_client, order["id"]) == after
    row = stored_row(session, ServiceOrderModel, order["id"])
    assert row is not None
    assert row.received_at == earlier
    assert _steps(session) == [("received", earlier), ("diagnosing", T0 + HOUR)]
    [entry] = audit_rows(session)[entries:]
    order_id = UUID(order["id"])
    assert audit_summary(entry) == (admin.id, "update", "service_order", order_id, order_id)
    assert entry.changes == {"received_at": {"before": T0.isoformat(), "after": earlier.isoformat()}}


def test_a_reception_that_is_missing_null_or_the_same_changes_nothing(
    admin_client: TestClient, vehicle: Vehicle, session: Session, clock: FixedClock
) -> None:
    order = _order(admin_client, vehicle)
    entries = len(audit_rows(session))
    # An order stored before this rule may be dated later than now; sending its form back is no mistake.
    clock.now = T0 - DAY

    for body in ({}, {"received_at": None}, {"received_at": _z(T0)}):
        assert _ok(admin_client.patch(f"{ORDERS}/{order['id']}", json=body)) == order
    assert len(audit_rows(session)) == entries


def _promised(client: TestClient, order: dict[str, Any], _clock: FixedClock) -> None:
    _ok(client.patch(f"{ORDERS}/{order['id']}", json={"promised_at": _z(T0 + HOUR)}))


def _moved(client: TestClient, order: dict[str, Any], clock: FixedClock) -> None:
    clock.advance(HOUR)
    _ok(_status(client, order["id"], "diagnosing"))
    clock.advance(HOUR)
    _ok(_status(client, order["id"], "received"))


def _told(client: TestClient, order: dict[str, Any], clock: FixedClock) -> None:
    clock.advance(2 * HOUR)
    _ok(_status(client, order["id"], "finished"))
    _ok(_notify(client, order["id"]), 201)
    _ok(_notify(client, order["id"], notified_at=_z(T0 + HOUR)), 201)


def _paid(client: TestClient, order: dict[str, Any], _clock: FixedClock) -> None:
    _ok(_pay(client, order["id"], paid_at=_z(T0 + HOUR - 30 * DAY)), 201)
    _ok(_pay(client, order["id"]), 201)


# Each of them leaves one hour after the reception as the latest moment it can be corrected to.
LIMITS = [(_promised, AFTER_PROMISED), (_moved, AFTER_STATUS), (_told, AFTER_NOTICE), (_paid, FAR_PAYMENT)]


@pytest.mark.parametrize(("happen", "detail"), LIMITS, ids=["promised", "status", "notice", "payment"])
def test_the_reception_cannot_be_later_than_what_happened_after_it(  # noqa: PLR0917 - fixtures
    admin_client: TestClient, vehicle: Vehicle, session: Session, clock: FixedClock, happen: Any, detail: str
) -> None:
    order = _order(admin_client, vehicle)
    happen(admin_client, order, clock)
    clock.advance(5 * DAY)
    before, entries, steps = _read(admin_client, order["id"]), len(audit_rows(session)), _steps(session)
    path = f"{ORDERS}/{order['id']}"

    late = admin_client.patch(path, json={"received_at": _z(T0 + HOUR + SECOND), "tower": "9"})

    assert _refused(late, detail)
    assert _read(admin_client, order["id"]) == before
    assert (len(audit_rows(session)), _steps(session)) == (entries, steps)
    assert _ok(admin_client.patch(path, json={"received_at": _z(T0 + HOUR)}))["received_at"] == _z(T0 + HOUR)


def test_the_reception_cannot_be_moved_to_the_future(
    admin_client: TestClient, vehicle: Vehicle, clock: FixedClock
) -> None:
    path = f"{ORDERS}/{_order(admin_client, vehicle)['id']}"
    clock.advance(DAY)

    assert _refused(admin_client.patch(path, json={"received_at": _z(T0 + DAY + SECOND)}), IN_THE_FUTURE)
    assert _ok(admin_client.patch(path, json={"received_at": _z(T0 + DAY)}))["received_at"] == _z(T0 + DAY)


def test_the_reception_and_the_promised_date_move_together(
    admin_client: TestClient, vehicle: Vehicle, clock: FixedClock
) -> None:
    path = f"{ORDERS}/{_order(admin_client, vehicle, promised_at=_z(T0 + HOUR))['id']}"
    clock.advance(3 * DAY)
    both = {"received_at": _z(T0 + 2 * DAY), "promised_at": _z(T0 + 3 * DAY)}

    assert _refused(admin_client.patch(path, json=both | {"promised_at": _z(T0 + DAY)}), AFTER_PROMISED)
    moved = _ok(admin_client.patch(path, json=both))

    assert {key: moved[key] for key in both} == both


def test_a_cancelled_notice_or_payment_does_not_hold_the_reception_back(
    admin_client: TestClient, vehicle: Vehicle, clock: FixedClock
) -> None:
    order = _order(admin_client, vehicle)
    path = f"{ORDERS}/{order['id']}"
    clock.advance(2 * DAY)
    paid = _ok(_pay(admin_client, order["id"], paid_at=_z(T0 - 30 * DAY)), 201)["payments"][0]
    _ok(_cancel(admin_client, order["id"], paid["id"]))
    _ok(_status(admin_client, order["id"], "finished"))
    notice = _ok(_notify(admin_client, order["id"], notified_at=_z(T0 + HOUR)), 201)["notifications"][0]
    _ok(admin_client.post(f"{path}/notifications/{notice['id']}/cancel", json={"reason": "Typed twice"}))

    assert _ok(admin_client.patch(path, json={"received_at": _z(T0 + DAY)}))["received_at"] == _z(T0 + DAY)


@pytest.mark.parametrize("status", ["delivered", "cancelled"])
def test_the_reception_of_a_closed_order_stays(
    admin_client: TestClient, vehicle: Vehicle, session: Session, clock: FixedClock, status: str
) -> None:
    order = _order(admin_client, vehicle)
    clock.advance(HOUR)
    _reach(admin_client, order["id"], status)
    steps = _steps(session)

    late = admin_client.patch(f"{ORDERS}/{order['id']}", json={"received_at": _z(T0 - DAY)})

    assert _refused(late, "A cancelled or delivered order cannot be edited")
    assert _steps(session) == steps


def test_a_reception_without_time_zone_is_refused(admin_client: TestClient, vehicle: Vehicle) -> None:
    order = _order(admin_client, vehicle)

    for moment in ("2026-12-12T09:00:00", ""):
        response = admin_client.patch(f"{ORDERS}/{order['id']}", json={"received_at": moment})
        assert response.status_code == 422, response.text
    assert _read(admin_client, order["id"]) == order
