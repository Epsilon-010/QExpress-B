from datetime import datetime
from enum import StrEnum
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Double,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    Uuid,
    true,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.modules.orders.domain.damage import MAX_DAMAGE_NOTE_LENGTH, DamageType, DamageView
from app.modules.orders.domain.inventory import (
    MAX_CONCEPT_NAME_LENGTH,
    MAX_INVENTORY_NOTE_LENGTH,
    Section,
    Subsection,
    ValueType,
)
from app.modules.orders.domain.notification import NotificationChannel
from app.modules.orders.domain.order import (
    MAX_COLOR_TAG_LENGTH,
    MAX_NOTES_LENGTH,
    MAX_ODOMETER_KM,
    MAX_STATUS_NOTE_LENGTH,
    MAX_TOWER_LENGTH,
    FuelLevel,
    OrderStatus,
)
from app.modules.orders.domain.payment import MAX_PAYMENT_CENTS, PaymentMethod
from app.modules.orders.domain.work import (
    MAX_CANCEL_REASON_LENGTH,
    MAX_QUANTITY,
    MAX_UNIT_PRICE_CENTS,
    MAX_WORK_DESCRIPTION_LENGTH,
    WorkKind,
    WorkStatus,
)
from app.shared.domain.phone import MAX_PHONE_LENGTH
from app.shared.infrastructure.database import Base, CreatedAt, UUIDPrimaryKey


def _one_of(column: str, values: type[StrEnum]) -> str:
    return f"{column} IN ({', '.join(repr(value.value) for value in values)})"


class InventoryConceptModel(UUIDPrimaryKey, CreatedAt, Base):
    """The catalog of the yes/no inventory. The migrations fill it; there is no screen to edit it."""

    __tablename__ = "inventory_concepts"
    __table_args__ = (
        CheckConstraint(_one_of("section", Section), name="section"),
        CheckConstraint(_one_of("subsection", Subsection), name="subsection"),
        CheckConstraint(_one_of("value_type", ValueType), name="value_type"),
    )

    section: Mapped[str] = mapped_column(String(20))
    subsection: Mapped[str | None] = mapped_column(String(20))
    name: Mapped[str] = mapped_column(String(MAX_CONCEPT_NAME_LENGTH))
    value_type: Mapped[str] = mapped_column(String(20))
    position: Mapped[int] = mapped_column(Integer)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())


class ServiceOrderModel(UUIDPrimaryKey, CreatedAt, Base):
    """Orders are never deleted, so nothing here cascades."""

    __tablename__ = "service_orders"
    __table_args__ = (
        CheckConstraint("folio_number > 0", name="folio_number"),
        CheckConstraint(_one_of("status", OrderStatus), name="status"),
        CheckConstraint(_one_of("fuel_level", FuelLevel), name="fuel_level"),
        CheckConstraint(_one_of("payment_method", PaymentMethod), name="payment_method"),
        CheckConstraint(f"odometer_km BETWEEN 0 AND {MAX_ODOMETER_KM}", name="odometer_km"),
        CheckConstraint("promised_at >= received_at", name="promised_at"),
        CheckConstraint("(request_id IS NULL) = (request_fingerprint IS NULL)", name="request"),
        # The order the listing is read in.
        Index("ix_service_orders_received_at_folio_number", "received_at", "folio_number"),
    )

    # Shown to people only; rows are referenced by `id`. This unique constraint is what guarantees
    # that two orders never share a folio.
    folio_number: Mapped[int] = mapped_column(Integer, unique=True)
    customer_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("customers.id"), index=True)
    vehicle_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("vehicles.id"), index=True)
    advisor_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("users.id"), index=True)
    status: Mapped[str] = mapped_column(String(20), index=True)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    promised_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    odometer_km: Mapped[int | None] = mapped_column(Integer)
    # One of the four marks of the gauge, as printed on the form: "1/4", "1/2", "3/4" or "1/1".
    fuel_level: Mapped[str | None] = mapped_column(String(3))
    tower: Mapped[str | None] = mapped_column(String(MAX_TOWER_LENGTH))
    color_tag: Mapped[str | None] = mapped_column(String(MAX_COLOR_TAG_LENGTH))
    notify_phone: Mapped[str | None] = mapped_column(String(MAX_PHONE_LENGTH))
    notes: Mapped[str | None] = mapped_column(String(MAX_NOTES_LENGTH))
    # The form of payment written on the paper form; the payments themselves are rows of `payments`.
    payment_method: Mapped[str | None] = mapped_column(String(20))
    # The private link of the customer. Stored as it is, because the staff copies it again from the order.
    tracking_token: Mapped[str | None] = mapped_column(String(64), unique=True)
    tracking_token_created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # {"customer": {...}, "vehicle": {...}} as they were when the order was closed; null while it is open.
    closed_snapshot: Mapped[dict[str, dict[str, str | None]] | None] = mapped_column(JSONB(none_as_null=True))
    # The request that created the order and the SHA-256 of what it asked for, so repeating it creates nothing.
    request_id: Mapped[UUID | None] = mapped_column(Uuid, unique=True)
    request_fingerprint: Mapped[str | None] = mapped_column(String(64))


class OrderInventoryItemModel(UUIDPrimaryKey, CreatedAt, Base):
    __tablename__ = "order_inventory_items"
    __table_args__ = (UniqueConstraint("order_id", "concept_id"),)

    order_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("service_orders.id"))
    concept_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("inventory_concepts.id"), index=True)
    # Null for a text concept, whose value is the note.
    present: Mapped[bool | None] = mapped_column(Boolean)
    note: Mapped[str | None] = mapped_column(String(MAX_INVENTORY_NOTE_LENGTH))


class OrderDamageMarkModel(UUIDPrimaryKey, CreatedAt, Base):
    """A mark on the damage diagram. `x` and `y` are a position on the view, from 0 to 1."""

    __tablename__ = "order_damage_marks"
    __table_args__ = (
        CheckConstraint(_one_of("view", DamageView), name="view"),
        CheckConstraint(_one_of("damage_type", DamageType), name="damage_type"),
        # NaN sorts above every number in Postgres, so the range also keeps it out.
        CheckConstraint("x BETWEEN 0 AND 1", name="x"),
        CheckConstraint("y BETWEEN 0 AND 1", name="y"),
    )

    order_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("service_orders.id"), index=True)
    view: Mapped[str] = mapped_column(String(10))
    x: Mapped[float] = mapped_column(Double)
    y: Mapped[float] = mapped_column(Double)
    damage_type: Mapped[str] = mapped_column(String(20))
    note: Mapped[str | None] = mapped_column(String(MAX_DAMAGE_NOTE_LENGTH))


class OrderWorkItemModel(UUIDPrimaryKey, CreatedAt, Base):
    """A line of the requested work. Money is whole cents; the totals are computed, never stored.

    Rows are never deleted: an item is cancelled with a reason and keeps its position.
    """

    __tablename__ = "order_work_items"
    __table_args__ = (
        CheckConstraint(_one_of("kind", WorkKind), name="kind"),
        CheckConstraint(_one_of("status", WorkStatus), name="status"),
        CheckConstraint(f"quantity BETWEEN 1 AND {MAX_QUANTITY}", name="quantity"),
        CheckConstraint(f"unit_price_cents BETWEEN 0 AND {MAX_UNIT_PRICE_CENTS}", name="unit_price_cents"),
        CheckConstraint(
            f"(status = '{WorkStatus.CANCELLED.value}') = (cancel_reason IS NOT NULL)", name="cancel_reason"
        ),
        # What guarantees that two items added at the same time never share a place.
        UniqueConstraint("order_id", "position"),
    )

    order_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("service_orders.id"), index=True)
    kind: Mapped[str] = mapped_column(String(20))
    description: Mapped[str] = mapped_column(String(MAX_WORK_DESCRIPTION_LENGTH))
    quantity: Mapped[int] = mapped_column(Integer)
    unit_price_cents: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20))
    # No cascade: a worker is deactivated, never deleted, and stays on the work it was given.
    worker_id: Mapped[UUID | None] = mapped_column(Uuid, ForeignKey("workers.id"))
    position: Mapped[int] = mapped_column(Integer)
    cancel_reason: Mapped[str | None] = mapped_column(String(MAX_CANCEL_REASON_LENGTH))


class OrderStatusHistoryModel(UUIDPrimaryKey, CreatedAt, Base):
    """The timeline of an order. Steps are only added; the date of the first one follows the reception."""

    __tablename__ = "order_status_history"
    __table_args__ = (
        CheckConstraint(_one_of("from_status", OrderStatus), name="from_status"),
        CheckConstraint(_one_of("to_status", OrderStatus), name="to_status"),
    )

    order_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("service_orders.id"), index=True)
    from_status: Mapped[str | None] = mapped_column(String(20))
    to_status: Mapped[str] = mapped_column(String(20))
    changed_by: Mapped[UUID] = mapped_column(Uuid, ForeignKey("users.id"), index=True)
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    note: Mapped[str | None] = mapped_column(String(MAX_STATUS_NOTE_LENGTH))


class OrderNotificationModel(UUIDPrimaryKey, CreatedAt, Base):
    """A notice to the customer that the vehicle is ready. The first one that stands starts the storage.

    Rows are never deleted: a notice is cancelled with a reason.
    """

    __tablename__ = "order_notifications"
    __table_args__ = (
        CheckConstraint(_one_of("channel", NotificationChannel), name="channel"),
        CheckConstraint("(cancelled_at IS NULL) = (cancel_reason IS NULL)", name="cancellation"),
    )

    order_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("service_orders.id"), index=True)
    channel: Mapped[str] = mapped_column(String(20))
    phone: Mapped[str] = mapped_column(String(MAX_PHONE_LENGTH))
    notified_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    notified_by: Mapped[UUID] = mapped_column(Uuid, ForeignKey("users.id"), index=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancel_reason: Mapped[str | None] = mapped_column(String(MAX_CANCEL_REASON_LENGTH))


class PaymentModel(UUIDPrimaryKey, CreatedAt, Base):
    """Money received for an order, in whole cents. Rows are never deleted: a payment is cancelled with a reason."""

    __tablename__ = "payments"
    __table_args__ = (
        CheckConstraint(_one_of("method", PaymentMethod), name="method"),
        CheckConstraint(f"amount_cents > 0 AND amount_cents <= {MAX_PAYMENT_CENTS}", name="amount_cents"),
        CheckConstraint("(cancelled_at IS NULL) = (cancel_reason IS NULL)", name="cancellation"),
    )

    order_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("service_orders.id"), index=True)
    method: Mapped[str] = mapped_column(String(20))
    # 64 bits: the limit of a payment does not fit a 32-bit integer.
    amount_cents: Mapped[int] = mapped_column(BigInteger)
    paid_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    received_by: Mapped[UUID] = mapped_column(Uuid, ForeignKey("users.id"), index=True)
    # How the browser names the request. This unique constraint is what guarantees one payment per request.
    request_id: Mapped[UUID | None] = mapped_column(Uuid, unique=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancel_reason: Mapped[str | None] = mapped_column(String(MAX_CANCEL_REASON_LENGTH))
