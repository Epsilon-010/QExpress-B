from collections.abc import Collection, Mapping, Sequence
from dataclasses import asdict
from datetime import UTC
from typing import Any
from uuid import UUID

from sqlalchemy import ColumnElement, Select, and_, case, delete, exists, false, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.modules.orders.domain.damage import DamageMark, DamageType, DamageView
from app.modules.orders.domain.errors import (
    FolioAlreadyTakenError,
    PaymentRequestReusedError,
    ReceptionRequestReusedError,
)
from app.modules.orders.domain.inventory import InventoryConcept, InventoryItem, Section, Subsection, ValueType
from app.modules.orders.domain.notification import NotificationChannel, OrderNotification
from app.modules.orders.domain.order import (
    CLOSED_STATUSES,
    FuelLevel,
    OrderMatch,
    OrderQuery,
    OrderRequest,
    OrderStatus,
    ServiceOrder,
    StatusChange,
)
from app.modules.orders.domain.parties import CustomerRecord, OrderParties, VehicleRecord
from app.modules.orders.domain.payment import Payment, PaymentMethod
from app.modules.orders.domain.tracking import TrackingLink
from app.modules.orders.domain.work import WorkItem, WorkKind, WorkStatus
from app.modules.orders.infrastructure.models import (
    InventoryConceptModel,
    OrderDamageMarkModel,
    OrderInventoryItemModel,
    OrderNotificationModel,
    OrderStatusHistoryModel,
    OrderWorkItemModel,
    PaymentModel,
    ServiceOrderModel,
)
from app.shared.domain.pagination import Page

_FOLIO_CONSTRAINT = "uq_service_orders_folio_number"
_FOLIO_LOCK = "service_orders:folio"
_REQUEST_CONSTRAINT = "uq_service_orders_request_id"
_REQUEST_LOCK = "service_orders:request:"
_PAYMENT_REQUEST_CONSTRAINT = "uq_payments_request_id"

# Sections left to right and concepts top to bottom, as on the paper form.
_CATALOG_ORDER = (
    case({section.value: rank for rank, section in enumerate(Section)}, value=InventoryConceptModel.section),
    InventoryConceptModel.position,
    InventoryConceptModel.id,
)


def _to_tracking_link(model: ServiceOrderModel) -> TrackingLink | None:
    if model.tracking_token is None or model.tracking_token_created_at is None:
        return None
    return TrackingLink(token=model.tracking_token, created_at=model.tracking_token_created_at.astimezone(UTC))


def _to_request(model: ServiceOrderModel) -> OrderRequest | None:
    if model.request_id is None or model.request_fingerprint is None:
        return None
    return OrderRequest(id=model.request_id, fingerprint=model.request_fingerprint)


def _to_snapshot(parties: OrderParties | None) -> dict[str, Any] | None:
    if parties is None:
        return None
    return {name: record | {"id": str(record["id"])} for name, record in asdict(parties).items()}


def _to_parties(snapshot: dict[str, Any] | None) -> OrderParties | None:
    if snapshot is None:
        return None
    customer, vehicle = snapshot["customer"], snapshot["vehicle"]
    return OrderParties(
        customer=CustomerRecord(**customer | {"id": UUID(customer["id"])}),
        vehicle=VehicleRecord(**vehicle | {"id": UUID(vehicle["id"])}),
    )


def _to_order(model: ServiceOrderModel) -> ServiceOrder:
    return ServiceOrder(
        id=model.id,
        folio_number=model.folio_number,
        customer_id=model.customer_id,
        vehicle_id=model.vehicle_id,
        advisor_id=model.advisor_id,
        status=OrderStatus(model.status),
        received_at=model.received_at.astimezone(UTC),
        promised_at=model.promised_at.astimezone(UTC) if model.promised_at else None,
        delivered_at=model.delivered_at.astimezone(UTC) if model.delivered_at else None,
        odometer_km=model.odometer_km,
        fuel_level=FuelLevel(model.fuel_level) if model.fuel_level else None,
        tower=model.tower,
        color_tag=model.color_tag,
        notify_phone=model.notify_phone,
        notes=model.notes,
        payment_method=PaymentMethod(model.payment_method) if model.payment_method else None,
        created_at=model.created_at.astimezone(UTC),
        tracking=_to_tracking_link(model),
        closed_with=_to_parties(model.closed_snapshot),
        request=_to_request(model),
    )


def _to_status_change(model: OrderStatusHistoryModel) -> StatusChange:
    return StatusChange(
        id=model.id,
        order_id=model.order_id,
        from_status=OrderStatus(model.from_status) if model.from_status else None,
        to_status=OrderStatus(model.to_status),
        changed_by=model.changed_by,
        changed_at=model.changed_at.astimezone(UTC),
        note=model.note,
    )


def _to_item(model: OrderInventoryItemModel) -> InventoryItem:
    return InventoryItem(
        id=model.id, order_id=model.order_id, concept_id=model.concept_id, present=model.present, note=model.note
    )


def _to_mark(model: OrderDamageMarkModel) -> DamageMark:
    return DamageMark(
        id=model.id,
        order_id=model.order_id,
        view=DamageView(model.view),
        x=model.x,
        y=model.y,
        damage_type=DamageType(model.damage_type),
        note=model.note,
        created_at=model.created_at.astimezone(UTC),
    )


def _to_work_item(model: OrderWorkItemModel) -> WorkItem:
    return WorkItem(
        id=model.id,
        order_id=model.order_id,
        kind=WorkKind(model.kind),
        description=model.description,
        quantity=model.quantity,
        unit_price_cents=model.unit_price_cents,
        status=WorkStatus(model.status),
        worker_id=model.worker_id,
        position=model.position,
        cancel_reason=model.cancel_reason,
        created_at=model.created_at.astimezone(UTC),
    )


def _to_notification(model: OrderNotificationModel) -> OrderNotification:
    return OrderNotification(
        id=model.id,
        order_id=model.order_id,
        channel=NotificationChannel(model.channel),
        phone=model.phone,
        notified_at=model.notified_at.astimezone(UTC),
        notified_by=model.notified_by,
        created_at=model.created_at.astimezone(UTC),
        cancelled_at=model.cancelled_at.astimezone(UTC) if model.cancelled_at else None,
        cancel_reason=model.cancel_reason,
    )


def _to_payment(model: PaymentModel) -> Payment:
    return Payment(
        id=model.id,
        order_id=model.order_id,
        method=PaymentMethod(model.method),
        amount_cents=model.amount_cents,
        paid_at=model.paid_at.astimezone(UTC),
        received_by=model.received_by,
        cancelled_at=model.cancelled_at.astimezone(UTC) if model.cancelled_at else None,
        cancel_reason=model.cancel_reason,
        created_at=model.created_at.astimezone(UTC),
        request_id=model.request_id,
    )


def _to_concept(model: InventoryConceptModel) -> InventoryConcept:
    return InventoryConcept(
        id=model.id,
        section=Section(model.section),
        subsection=Subsection(model.subsection) if model.subsection else None,
        name=model.name,
        value_type=ValueType(model.value_type),
        position=model.position,
        is_active=model.is_active,
    )


def _violated_constraint(error: IntegrityError) -> str | None:
    diagnostics = getattr(error.orig, "diag", None)
    return getattr(diagnostics, "constraint_name", None)


def _match_clauses(match: OrderMatch) -> list[ColumnElement[bool]]:
    """The SQL form of `OrderMatch.matches`: an order that passes one of these is found."""
    clauses: list[ColumnElement[bool]] = [false()]
    if match.folio_number is not None:
        clauses.append(ServiceOrderModel.folio_number == match.folio_number)
    kept = ServiceOrderModel.closed_snapshot
    if match.customer_ids:
        clauses.append(and_(kept.is_(None), ServiceOrderModel.customer_id.in_(match.customer_ids)))
    if match.vehicle_ids:
        clauses.append(and_(kept.is_(None), ServiceOrderModel.vehicle_id.in_(match.vehicle_ids)))
    if match.name is not None:
        clauses.append(kept["customer", "name"].as_string().icontains(match.name, autoescape=True))
    if match.plates is not None:
        clauses.append(kept["vehicle", "plates"].as_string().contains(match.plates, autoescape=True))
    return clauses


def _conditions(query: OrderQuery) -> list[ColumnElement[bool]]:
    """The SQL form of `OrderQuery.accepts`."""
    conditions: list[ColumnElement[bool]] = []
    if query.status is not None:
        conditions.append(ServiceOrderModel.status == query.status.value)
    if query.customer_id is not None:
        conditions.append(ServiceOrderModel.customer_id == query.customer_id)
    if query.vehicle_id is not None:
        conditions.append(ServiceOrderModel.vehicle_id == query.vehicle_id)
    if query.match is not None:
        conditions.append(or_(*_match_clauses(query.match)))
    return conditions


class SqlAlchemyOrderRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def _one(self, statement: Select[ServiceOrderModel]) -> ServiceOrderModel | None:
        # Always read the row again: another request may have changed it since this session saw it.
        return self._session.scalars(statement.execution_options(populate_existing=True)).one_or_none()

    def next_folio_number(self) -> int:
        # One lock for every creation: the next request waits here until this transaction ends and
        # then reads a maximum that already includes this order.
        self._session.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(_FOLIO_LOCK, 0))))
        return (self._session.scalar(select(func.max(ServiceOrderModel.folio_number))) or 0) + 1

    def add(self, order: ServiceOrder) -> None:
        self._session.add(
            ServiceOrderModel(
                id=order.id,
                folio_number=order.folio_number,
                customer_id=order.customer_id,
                vehicle_id=order.vehicle_id,
                advisor_id=order.advisor_id,
                status=order.status.value,
                received_at=order.received_at,
                promised_at=order.promised_at,
                delivered_at=order.delivered_at,
                odometer_km=order.odometer_km,
                fuel_level=order.fuel_level.value if order.fuel_level else None,
                tower=order.tower,
                color_tag=order.color_tag,
                notify_phone=order.notify_phone,
                notes=order.notes,
                payment_method=order.payment_method.value if order.payment_method else None,
                created_at=order.created_at,
                closed_snapshot=_to_snapshot(order.closed_with),
                request_id=order.request.id if order.request else None,
                request_fingerprint=order.request.fingerprint if order.request else None,
            )
        )
        try:
            self._session.flush()
        except IntegrityError as error:
            if _violated_constraint(error) == _FOLIO_CONSTRAINT:
                raise FolioAlreadyTakenError from error
            if _violated_constraint(error) == _REQUEST_CONSTRAINT:
                raise ReceptionRequestReusedError from error
            raise

    def find_by_request(self, request_id: UUID) -> ServiceOrder | None:
        # The order may not exist yet, so there is no row to lock: the lock is on the id itself.
        key = f"{_REQUEST_LOCK}{request_id}"
        self._session.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(key, 0))))
        model = self._one(select(ServiceOrderModel).where(ServiceOrderModel.request_id == request_id))
        return _to_order(model) if model else None

    def update(self, order: ServiceOrder) -> None:
        model = self._one(select(ServiceOrderModel).where(ServiceOrderModel.id == order.id))
        assert model is not None, "update() is called for an order that was just read"
        model.received_at = order.received_at
        model.promised_at = order.promised_at
        model.odometer_km = order.odometer_km
        model.fuel_level = order.fuel_level.value if order.fuel_level else None
        model.tower = order.tower
        model.color_tag = order.color_tag
        model.notify_phone = order.notify_phone
        model.notes = order.notes
        model.payment_method = order.payment_method.value if order.payment_method else None
        self._session.flush()

    def update_status(self, order: ServiceOrder) -> None:
        model = self._one(select(ServiceOrderModel).where(ServiceOrderModel.id == order.id))
        assert model is not None, "update_status() is called for an order that was just read"
        model.status = order.status.value
        model.delivered_at = order.delivered_at
        model.closed_snapshot = _to_snapshot(order.closed_with)
        self._session.flush()

    def save_tracking_link(self, order: ServiceOrder) -> None:
        model = self._one(select(ServiceOrderModel).where(ServiceOrderModel.id == order.id))
        assert model is not None, "save_tracking_link() is called for an order that was just read"
        model.tracking_token = order.tracking.token if order.tracking else None
        model.tracking_token_created_at = order.tracking.created_at if order.tracking else None
        self._session.flush()

    def find_by_tracking_token(self, token: str) -> ServiceOrder | None:
        model = self._one(select(ServiceOrderModel).where(ServiceOrderModel.tracking_token == token))
        return _to_order(model) if model else None

    def get(self, order_id: UUID) -> ServiceOrder | None:
        model = self._one(select(ServiceOrderModel).where(ServiceOrderModel.id == order_id))
        return _to_order(model) if model else None

    def get_for_update(self, order_id: UUID) -> ServiceOrder | None:
        model = self._one(select(ServiceOrderModel).where(ServiceOrderModel.id == order_id).with_for_update())
        return _to_order(model) if model else None

    def has_open_order(self, vehicle_id: UUID) -> bool:
        is_open = ServiceOrderModel.status.not_in([status.value for status in CLOSED_STATUSES])
        return bool(self._session.scalar(select(exists().where(ServiceOrderModel.vehicle_id == vehicle_id, is_open))))

    def search(self, query: OrderQuery, limit: int, offset: int) -> Page[ServiceOrder]:
        conditions = _conditions(query)
        total = self._session.scalar(select(func.count()).select_from(ServiceOrderModel).where(*conditions)) or 0
        statement = (
            select(ServiceOrderModel)
            .where(*conditions)
            .order_by(ServiceOrderModel.received_at.desc(), ServiceOrderModel.folio_number.desc())
            .limit(limit)
            .offset(offset)
        )
        rows = self._session.scalars(statement.execution_options(populate_existing=True))
        return Page(items=[_to_order(model) for model in rows], total=total)

    def folio_numbers(self, order_ids: Collection[UUID]) -> Mapping[UUID, int]:
        statement = select(ServiceOrderModel.id, ServiceOrderModel.folio_number)
        rows = self._session.execute(statement.where(ServiceOrderModel.id.in_(order_ids)))
        return {row.id: row.folio_number for row in rows}

    def add_status_change(self, change: StatusChange) -> None:
        self._session.add(
            OrderStatusHistoryModel(
                id=change.id,
                order_id=change.order_id,
                from_status=change.from_status.value if change.from_status else None,
                to_status=change.to_status.value,
                changed_by=change.changed_by,
                changed_at=change.changed_at,
                note=change.note,
            )
        )
        self._session.flush()

    def redate_reception_step(self, order: ServiceOrder) -> None:
        self._session.execute(
            update(OrderStatusHistoryModel)
            .where(OrderStatusHistoryModel.order_id == order.id, OrderStatusHistoryModel.from_status.is_(None))
            .values(changed_at=order.received_at)
        )

    def status_history(self, order_id: UUID) -> list[StatusChange]:
        statement = (
            select(OrderStatusHistoryModel)
            .where(OrderStatusHistoryModel.order_id == order_id)
            .order_by(
                OrderStatusHistoryModel.changed_at, OrderStatusHistoryModel.created_at, OrderStatusHistoryModel.id
            )
        )
        rows = self._session.scalars(statement.execution_options(populate_existing=True))
        return [_to_status_change(model) for model in rows]

    def inventory(self, order_id: UUID) -> list[InventoryItem]:
        statement = (
            select(OrderInventoryItemModel)
            .join(InventoryConceptModel, InventoryConceptModel.id == OrderInventoryItemModel.concept_id)
            .where(OrderInventoryItemModel.order_id == order_id)
            .order_by(*_CATALOG_ORDER)
        )
        rows = self._session.scalars(statement.execution_options(populate_existing=True))
        return [_to_item(model) for model in rows]

    def replace_inventory(self, order_id: UUID, items: Sequence[InventoryItem]) -> None:
        # The rows are the current answers only; what they were before stays in the audit trail.
        self._session.execute(delete(OrderInventoryItemModel).where(OrderInventoryItemModel.order_id == order_id))
        self._session.add_all(
            OrderInventoryItemModel(
                id=item.id, order_id=item.order_id, concept_id=item.concept_id, present=item.present, note=item.note
            )
            for item in items
        )
        self._session.flush()

    def _mark_row(self, mark_id: UUID) -> OrderDamageMarkModel | None:
        statement = select(OrderDamageMarkModel).where(OrderDamageMarkModel.id == mark_id)
        return self._session.scalars(statement.execution_options(populate_existing=True)).one_or_none()

    def damage_marks(self, order_id: UUID) -> list[DamageMark]:
        statement = (
            select(OrderDamageMarkModel)
            .where(OrderDamageMarkModel.order_id == order_id)
            .order_by(OrderDamageMarkModel.created_at, OrderDamageMarkModel.id)
        )
        rows = self._session.scalars(statement.execution_options(populate_existing=True))
        return [_to_mark(model) for model in rows]

    def count_damage_marks(self, order_id: UUID) -> int:
        statement = select(func.count()).select_from(OrderDamageMarkModel)
        return self._session.scalar(statement.where(OrderDamageMarkModel.order_id == order_id)) or 0

    def get_damage_mark(self, order_id: UUID, mark_id: UUID) -> DamageMark | None:
        model = self._mark_row(mark_id)
        return _to_mark(model) if model is not None and model.order_id == order_id else None

    def add_damage_mark(self, mark: DamageMark) -> None:
        self._session.add(
            OrderDamageMarkModel(
                id=mark.id,
                order_id=mark.order_id,
                view=mark.view.value,
                x=mark.x,
                y=mark.y,
                damage_type=mark.damage_type.value,
                note=mark.note,
                created_at=mark.created_at,
            )
        )
        self._session.flush()

    def update_damage_mark(self, mark: DamageMark) -> None:
        model = self._mark_row(mark.id)
        assert model is not None, "update_damage_mark() is called for a mark that was just read"
        model.damage_type = mark.damage_type.value
        model.note = mark.note
        self._session.flush()

    def remove_damage_mark(self, mark_id: UUID) -> None:
        # The row goes away; what the mark was stays in the audit trail.
        self._session.execute(delete(OrderDamageMarkModel).where(OrderDamageMarkModel.id == mark_id))

    def _work_row(self, item_id: UUID) -> OrderWorkItemModel | None:
        statement = select(OrderWorkItemModel).where(OrderWorkItemModel.id == item_id)
        return self._session.scalars(statement.execution_options(populate_existing=True)).one_or_none()

    def work_items(self, order_id: UUID) -> list[WorkItem]:
        statement = (
            select(OrderWorkItemModel)
            .where(OrderWorkItemModel.order_id == order_id)
            .order_by(OrderWorkItemModel.position)
        )
        rows = self._session.scalars(statement.execution_options(populate_existing=True))
        return [_to_work_item(model) for model in rows]

    def count_work_items(self, order_id: UUID) -> int:
        statement = select(func.count()).select_from(OrderWorkItemModel)
        return self._session.scalar(statement.where(OrderWorkItemModel.order_id == order_id)) or 0

    def get_work_item(self, order_id: UUID, item_id: UUID) -> WorkItem | None:
        model = self._work_row(item_id)
        return _to_work_item(model) if model is not None and model.order_id == order_id else None

    def add_work_item(self, item: WorkItem) -> None:
        self._session.add(
            OrderWorkItemModel(
                id=item.id,
                order_id=item.order_id,
                kind=item.kind.value,
                description=item.description,
                quantity=item.quantity,
                unit_price_cents=item.unit_price_cents,
                status=item.status.value,
                worker_id=item.worker_id,
                position=item.position,
                cancel_reason=item.cancel_reason,
                created_at=item.created_at,
            )
        )
        self._session.flush()

    def update_work_item(self, item: WorkItem) -> None:
        model = self._work_row(item.id)
        assert model is not None, "update_work_item() is called for an item that was just read"
        model.kind = item.kind.value
        model.description = item.description
        model.quantity = item.quantity
        model.unit_price_cents = item.unit_price_cents
        model.status = item.status.value
        model.worker_id = item.worker_id
        model.cancel_reason = item.cancel_reason
        self._session.flush()

    def _notification_row(self, notification_id: UUID) -> OrderNotificationModel | None:
        statement = select(OrderNotificationModel).where(OrderNotificationModel.id == notification_id)
        return self._session.scalars(statement.execution_options(populate_existing=True)).one_or_none()

    def notifications(self, order_id: UUID) -> list[OrderNotification]:
        statement = (
            select(OrderNotificationModel)
            .where(OrderNotificationModel.order_id == order_id)
            .order_by(OrderNotificationModel.notified_at, OrderNotificationModel.created_at, OrderNotificationModel.id)
        )
        rows = self._session.scalars(statement.execution_options(populate_existing=True))
        return [_to_notification(model) for model in rows]

    def count_notifications(self, order_id: UUID) -> int:
        statement = select(func.count()).select_from(OrderNotificationModel)
        return self._session.scalar(statement.where(OrderNotificationModel.order_id == order_id)) or 0

    def get_notification(self, order_id: UUID, notification_id: UUID) -> OrderNotification | None:
        model = self._notification_row(notification_id)
        return _to_notification(model) if model is not None and model.order_id == order_id else None

    def add_notification(self, notification: OrderNotification) -> None:
        self._session.add(
            OrderNotificationModel(
                id=notification.id,
                order_id=notification.order_id,
                channel=notification.channel.value,
                phone=notification.phone,
                notified_at=notification.notified_at,
                notified_by=notification.notified_by,
                cancelled_at=notification.cancelled_at,
                cancel_reason=notification.cancel_reason,
                created_at=notification.created_at,
            )
        )
        self._session.flush()

    def update_notification(self, notification: OrderNotification) -> None:
        model = self._notification_row(notification.id)
        assert model is not None, "update_notification() is called for a notice that was just read"
        model.cancelled_at = notification.cancelled_at
        model.cancel_reason = notification.cancel_reason
        self._session.flush()

    def _payment_row(self, payment_id: UUID) -> PaymentModel | None:
        statement = select(PaymentModel).where(PaymentModel.id == payment_id)
        return self._session.scalars(statement.execution_options(populate_existing=True)).one_or_none()

    def payments(self, order_id: UUID) -> list[Payment]:
        statement = (
            select(PaymentModel)
            .where(PaymentModel.order_id == order_id)
            .order_by(PaymentModel.paid_at, PaymentModel.created_at, PaymentModel.id)
        )
        rows = self._session.scalars(statement.execution_options(populate_existing=True))
        return [_to_payment(model) for model in rows]

    def count_payments(self, order_id: UUID) -> int:
        statement = select(func.count()).select_from(PaymentModel)
        return self._session.scalar(statement.where(PaymentModel.order_id == order_id)) or 0

    def get_payment(self, order_id: UUID, payment_id: UUID) -> Payment | None:
        model = self._payment_row(payment_id)
        return _to_payment(model) if model is not None and model.order_id == order_id else None

    def find_payment_by_request(self, request_id: UUID) -> Payment | None:
        statement = select(PaymentModel).where(PaymentModel.request_id == request_id)
        model = self._session.scalars(statement.execution_options(populate_existing=True)).one_or_none()
        return _to_payment(model) if model else None

    def add_payment(self, payment: Payment) -> None:
        self._session.add(
            PaymentModel(
                id=payment.id,
                order_id=payment.order_id,
                method=payment.method.value,
                amount_cents=payment.amount_cents,
                paid_at=payment.paid_at,
                received_by=payment.received_by,
                cancelled_at=payment.cancelled_at,
                cancel_reason=payment.cancel_reason,
                created_at=payment.created_at,
                request_id=payment.request_id,
            )
        )
        try:
            self._session.flush()
        except IntegrityError as error:
            # The same request on two orders at once: their locks are different, so only the index sees it.
            if _violated_constraint(error) == _PAYMENT_REQUEST_CONSTRAINT:
                raise PaymentRequestReusedError from error
            raise

    def update_payment(self, payment: Payment) -> None:
        model = self._payment_row(payment.id)
        assert model is not None, "update_payment() is called for a payment that was just read"
        model.cancelled_at = payment.cancelled_at
        model.cancel_reason = payment.cancel_reason
        self._session.flush()


class SqlAlchemyInventoryCatalog:
    def __init__(self, session: Session) -> None:
        self._session = session

    def list_active(self) -> list[InventoryConcept]:
        statement = select(InventoryConceptModel).where(InventoryConceptModel.is_active).order_by(*_CATALOG_ORDER)
        rows = self._session.scalars(statement.execution_options(populate_existing=True))
        return [_to_concept(model) for model in rows]

    def names(self, concept_ids: Collection[UUID]) -> Mapping[UUID, str]:
        statement = select(InventoryConceptModel.id, InventoryConceptModel.name)
        rows = self._session.execute(statement.where(InventoryConceptModel.id.in_(concept_ids)))
        return {row.id: row.name for row in rows}
