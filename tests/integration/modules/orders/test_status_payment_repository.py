from dataclasses import replace
from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.modules.audit.application.audit_trail import AuditTrail
from app.modules.audit.domain.audit import AuditEntry
from app.modules.audit.infrastructure.models import AuditLogModel
from app.modules.customers.application.use_cases import CustomerLookup
from app.modules.customers.infrastructure.repository import SqlAlchemyCustomerRepository
from app.modules.orders.application.use_cases import (
    AddPayment,
    AddPaymentCommand,
    CancelPayment,
    ChangeOrderStatus,
    OrderDetails,
    RecordNotification,
    RecordNotificationCommand,
)
from app.modules.orders.domain.notification import NotificationChannel, OrderNotification
from app.modules.orders.domain.order import FuelLevel, OrderStatus
from app.modules.orders.domain.payment import MAX_PAYMENT_CENTS, Payment, PaymentMethod
from app.modules.orders.infrastructure.models import (
    OrderNotificationModel,
    OrderStatusHistoryModel,
    PaymentModel,
    ServiceOrderModel,
)
from app.modules.users.application.use_cases import UserLookup
from app.modules.users.domain.user import User
from app.modules.users.infrastructure.repository import SqlAlchemyUserRepository
from app.modules.vehicles.application.use_cases import VehicleLookup
from app.modules.vehicles.infrastructure.repository import SqlAlchemyVehicleRepository
from app.modules.workers.application.use_cases import WorkerLookup
from app.modules.workers.infrastructure.repository import SqlAlchemyWorkerRepository
from app.shared.infrastructure.unit_of_work import SqlAlchemyUnitOfWork
from tests.integration.modules.orders.test_order_repository import RECEIVED, World
from tests.integration.modules.support import count, stored_row
from tests.unit.modules.fakes import FixedClock

HOUR = timedelta(hours=1)


@pytest.fixture
def world(session: Session, admin: User) -> World:
    return World(session, admin)


def _a_day_later() -> FixedClock:
    """A clock one day after the orders of `World` were received."""
    clock = FixedClock()
    clock.advance(timedelta(days=1))
    return clock


def _notice(order_id: UUID, user_id: UUID, **fields: object) -> OrderNotification:
    values: dict[str, object] = {
        "channel": NotificationChannel.CALL,
        "phone": "5551234567",
        "notified_at": RECEIVED + HOUR,
        "created_at": RECEIVED + HOUR,
    } | fields
    return OrderNotification(id=uuid4(), order_id=order_id, notified_by=user_id, **values)  # type: ignore[arg-type]


def _payment(order_id: UUID, user_id: UUID, **fields: object) -> Payment:
    values: dict[str, object] = {
        "method": PaymentMethod.CASH,
        "amount_cents": 50_000,
        "paid_at": RECEIVED + HOUR,
        "cancelled_at": None,
        "cancel_reason": None,
        "created_at": RECEIVED + HOUR,
    } | fields
    return Payment(id=uuid4(), order_id=order_id, received_by=user_id, **values)  # type: ignore[arg-type]


def test_the_payment_method_round_trips_and_is_saved_with_the_reception_fields(world: World, session: Session) -> None:
    order = world.stored(1, payment_method=PaymentMethod.CARD)
    bare = world.stored(2)

    world.orders.update(replace(order, payment_method=PaymentMethod.TRANSFER, status=OrderStatus.DELIVERED))
    session.commit()

    assert world.orders.get(order.id) == replace(order, payment_method=PaymentMethod.TRANSFER)
    assert world.orders.get(bare.id) == bare
    row = stored_row(session, ServiceOrderModel, order.id)
    assert row is not None
    assert (row.payment_method, row.status) == ("transfer", "received")


def test_a_status_update_saves_the_status_and_the_delivery_date_and_nothing_else(
    world: World, session: Session
) -> None:
    order, other = world.stored(1, tower="3", fuel_level=FuelLevel.HALF), world.stored(2)
    delivered_at = RECEIVED + timedelta(days=2)
    moved = replace(order, status=OrderStatus.DELIVERED, delivered_at=delivered_at)

    world.orders.update_status(replace(moved, tower="9", fuel_level=None, notes="other", folio_number=99))
    session.commit()

    assert world.orders.get(order.id) == moved
    assert world.orders.get(other.id) == other
    row = stored_row(session, ServiceOrderModel, order.id)
    assert row is not None
    assert (row.status, row.delivered_at, row.tower, row.fuel_level, row.folio_number) == (
        "delivered",
        delivered_at,
        "3",
        "1/2",
        1,
    )


def test_notices_round_trip_and_are_read_oldest_first_for_their_order_only(
    world: World, session: Session, staff: User
) -> None:
    order, other = world.stored(1), world.stored(2)
    late = _notice(order.id, world.advisor.id, notified_at=RECEIVED + 5 * HOUR, channel=NotificationChannel.MESSAGE)
    early = _notice(order.id, staff.id, phone="555 000 1111", created_at=RECEIVED + 9 * HOUR)
    # Two notices given at the same moment go in the order they were written down.
    same_moment = _notice(order.id, staff.id, created_at=RECEIVED + 10 * HOUR)
    foreign = _notice(other.id, staff.id)

    for notice in (late, foreign, same_moment, early):
        world.orders.add_notification(notice)
    session.commit()

    assert world.orders.notifications(order.id) == [early, same_moment, late]
    assert world.orders.notifications(other.id) == [foreign]
    assert world.orders.notifications(uuid4()) == []
    counts = [world.orders.count_notifications(order_id) for order_id in (order.id, other.id, uuid4())]
    assert counts == [3, 1, 0]
    row = stored_row(session, OrderNotificationModel, early.id)
    assert row is not None
    assert (row.order_id, row.channel, row.phone, row.notified_at, row.notified_by, row.created_at) == (
        order.id,
        "call",
        "555 000 1111",
        RECEIVED + HOUR,
        staff.id,
        RECEIVED + 9 * HOUR,
    )


def test_payments_round_trip_and_are_read_oldest_first_for_their_order_only(
    world: World, session: Session, staff: User
) -> None:
    order, other = world.stored(1), world.stored(2)
    late = _payment(order.id, staff.id, paid_at=RECEIVED + 5 * HOUR, method=PaymentMethod.OTHER)
    early = _payment(order.id, world.advisor.id, amount_cents=MAX_PAYMENT_CENTS, created_at=RECEIVED + 9 * HOUR)
    cancelled = _payment(
        order.id,
        staff.id,
        amount_cents=1,
        method=PaymentMethod.TRANSFER,
        created_at=RECEIVED + 10 * HOUR,
        cancelled_at=RECEIVED + 11 * HOUR,
        cancel_reason="Typed twice",
    )
    foreign = _payment(other.id, staff.id, method=PaymentMethod.CARD)

    for payment in (late, foreign, cancelled, early):
        world.orders.add_payment(payment)
    session.commit()

    assert world.orders.payments(order.id) == [early, cancelled, late]
    assert world.orders.payments(other.id) == [foreign]
    assert world.orders.payments(uuid4()) == []
    assert [world.orders.count_payments(order_id) for order_id in (order.id, other.id, uuid4())] == [3, 1, 0]
    assert world.orders.get_payment(order.id, early.id) == early
    assert world.orders.get_payment(other.id, early.id) is None
    assert world.orders.get_payment(order.id, uuid4()) is None
    row = stored_row(session, PaymentModel, cancelled.id)
    assert row is not None
    assert (row.order_id, row.method, row.amount_cents, row.paid_at, row.received_by) == (
        order.id,
        "transfer",
        1,
        RECEIVED + HOUR,
        staff.id,
    )
    assert (row.cancelled_at, row.cancel_reason, row.created_at) == (
        RECEIVED + 11 * HOUR,
        "Typed twice",
        RECEIVED + 10 * HOUR,
    )
    big = stored_row(session, PaymentModel, early.id)
    assert big is not None
    assert big.amount_cents == 9_999_999_999


def test_updating_a_payment_saves_its_cancellation_and_nothing_else(
    world: World, session: Session, staff: User
) -> None:
    order, other = world.stored(1), world.stored(2)
    payment, kept = _payment(order.id, staff.id), _payment(order.id, staff.id, paid_at=RECEIVED + 2 * HOUR)
    world.orders.add_payment(payment)
    world.orders.add_payment(kept)
    session.commit()
    cancelled = replace(payment, cancelled_at=RECEIVED + 3 * HOUR, cancel_reason="Typed twice")

    world.orders.update_payment(
        replace(cancelled, order_id=other.id, amount_cents=1, method=PaymentMethod.CARD, paid_at=RECEIVED)
    )
    session.commit()

    assert world.orders.payments(order.id) == [cancelled, kept]
    assert world.orders.payments(other.id) == []


def test_the_database_refuses_notices_and_payments_that_break_its_rules(
    world: World, session: Session, admin: User
) -> None:
    order = world.stored(1)
    notice: dict[str, object] = {
        "order_id": order.id,
        "channel": "call",
        "phone": "5551234567",
        "notified_at": RECEIVED,
        "notified_by": admin.id,
    }
    payment: dict[str, object] = {
        "order_id": order.id,
        "method": "cash",
        "amount_cents": 100,
        "paid_at": RECEIVED,
        "received_by": admin.id,
    }
    broken: list[tuple[type, dict[str, object], str]] = [
        (OrderNotificationModel, notice | {"channel": "email"}, "ck_order_notifications_channel"),
        (OrderNotificationModel, notice | {"order_id": uuid4()}, "fk_order_notifications_order_id_service_orders"),
        (OrderNotificationModel, notice | {"notified_by": uuid4()}, "fk_order_notifications_notified_by_users"),
        (PaymentModel, payment | {"method": "check"}, "ck_payments_method"),
        (PaymentModel, payment | {"amount_cents": 0}, "ck_payments_amount_cents"),
        (PaymentModel, payment | {"amount_cents": -100}, "ck_payments_amount_cents"),
        (PaymentModel, payment | {"amount_cents": MAX_PAYMENT_CENTS + 1}, "ck_payments_amount_cents"),
        (PaymentModel, payment | {"cancelled_at": RECEIVED}, "ck_payments_cancellation"),
        (PaymentModel, payment | {"cancel_reason": "Typed twice"}, "ck_payments_cancellation"),
        (PaymentModel, payment | {"order_id": uuid4()}, "fk_payments_order_id_service_orders"),
        (PaymentModel, payment | {"received_by": uuid4()}, "fk_payments_received_by_users"),
    ]

    for model, values, constraint in broken:
        session.add(model(**values))
        with pytest.raises(IntegrityError, match=constraint):
            session.flush()
        session.rollback()

    session.add(OrderNotificationModel(**notice))
    session.add(PaymentModel(**payment | {"cancelled_at": RECEIVED, "cancel_reason": "Typed twice"}))
    session.commit()
    assert (count(session, OrderNotificationModel), count(session, PaymentModel)) == (1, 1)


def test_a_move_a_notice_or_a_payment_is_not_stored_when_its_audit_entry_cannot_be_written(
    world: World, session: Session, engine: Engine, admin: User
) -> None:
    class BrokenRecorder:
        def record(self, entry: AuditEntry) -> None:
            raise RuntimeError("audit storage is down")

        def has_activity(self, user_id: object) -> bool:
            return False

    received = world.stored(1)
    finished = world.stored(2, status=OrderStatus.FINISHED)
    kept = _payment(received.id, admin.id)
    world.orders.add_payment(kept)
    session.commit()
    broken, clock = BrokenRecorder(), _a_day_later()
    uow, audit = SqlAlchemyUnitOfWork(session), AuditTrail(broken, broken)
    customers = CustomerLookup(SqlAlchemyCustomerRepository(session))
    details = OrderDetails(
        world.orders,
        customers,
        VehicleLookup(SqlAlchemyVehicleRepository(session)),
        UserLookup(SqlAlchemyUserRepository(session)),
        WorkerLookup(SqlAlchemyWorkerRepository(session)),
        clock,
        public_url="https://example.com",
    )
    notice = RecordNotificationCommand(channel=NotificationChannel.CALL, notified_at=RECEIVED + HOUR)
    cash = AddPaymentCommand(method=PaymentMethod.CASH, amount_cents=100)

    with pytest.raises(RuntimeError, match="audit storage is down"):
        ChangeOrderStatus(uow, world.orders, details, audit, clock)(admin.id, received.id, OrderStatus.DIAGNOSING)
    with pytest.raises(RuntimeError, match="audit storage is down"):
        ChangeOrderStatus(uow, world.orders, details, audit, clock)(admin.id, finished.id, OrderStatus.DELIVERED)
    with pytest.raises(RuntimeError, match="audit storage is down"):
        ChangeOrderStatus(uow, world.orders, details, audit, clock)(admin.id, received.id, OrderStatus.CANCELLED, "Why")
    with pytest.raises(RuntimeError, match="audit storage is down"):
        RecordNotification(uow, world.orders, customers, details, audit, clock)(admin.id, finished.id, notice)
    with pytest.raises(RuntimeError, match="audit storage is down"):
        AddPayment(uow, world.orders, details, audit, clock)(admin.id, received.id, cash)
    with pytest.raises(RuntimeError, match="audit storage is down"):
        CancelPayment(uow, world.orders, details, audit, clock)(admin.id, received.id, kept.id, "Typed twice")

    with Session(engine) as another:
        orders = another.scalars(select(ServiceOrderModel).order_by(ServiceOrderModel.folio_number))
        assert [(row.status, row.delivered_at) for row in orders] == [("received", None), ("finished", None)]
        assert count(another, OrderStatusHistoryModel) == 0
        assert count(another, OrderNotificationModel) == 0
        [row] = another.scalars(select(PaymentModel))
        assert (row.id, row.cancelled_at, row.cancel_reason) == (kept.id, None, None)
        assert count(another, AuditLogModel) == 0


def test_a_notice_whose_move_cannot_be_audited_leaves_neither_the_notice_nor_the_move(
    world: World, session: Session, engine: Engine, admin: User
) -> None:
    class FailsOnTheMove:
        """Takes the entry of the notice and breaks on the one of the status."""

        def __init__(self) -> None:
            self.taken: list[str] = []

        def record(self, entry: AuditEntry) -> None:
            if entry.entity_type == "service_order":
                raise RuntimeError("audit storage is down")
            self.taken.append(entry.entity_type)

        def has_activity(self, user_id: object) -> bool:
            return False

    finished = world.stored(1, status=OrderStatus.FINISHED)
    recorder, clock = FailsOnTheMove(), _a_day_later()
    customers = CustomerLookup(SqlAlchemyCustomerRepository(session))
    details = OrderDetails(
        world.orders,
        customers,
        VehicleLookup(SqlAlchemyVehicleRepository(session)),
        UserLookup(SqlAlchemyUserRepository(session)),
        WorkerLookup(SqlAlchemyWorkerRepository(session)),
        clock,
        public_url="https://example.com",
    )
    record = RecordNotification(
        SqlAlchemyUnitOfWork(session), world.orders, customers, details, AuditTrail(recorder, recorder), clock
    )

    with pytest.raises(RuntimeError, match="audit storage is down"):
        record(
            admin.id, finished.id, RecordNotificationCommand(NotificationChannel.MESSAGE, notified_at=RECEIVED + HOUR)
        )

    assert recorder.taken == ["order_notification"]
    with Session(engine) as another:
        assert another.scalars(select(ServiceOrderModel.status)).all() == ["finished"]
        assert count(another, OrderNotificationModel) == 0
        assert count(another, OrderStatusHistoryModel) == 0
