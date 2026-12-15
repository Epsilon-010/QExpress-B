"""Every table of the system, imported in one place so Alembic sees the whole schema."""

from app.modules.audit.infrastructure.models import AuditLogModel
from app.modules.auth.infrastructure.models import LoginAttemptModel, RefreshTokenModel
from app.modules.customers.infrastructure.models import CustomerModel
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
from app.modules.tracking.infrastructure.models import FailedLookupModel
from app.modules.users.infrastructure.models import UserModel
from app.modules.vehicles.infrastructure.models import VehicleModel
from app.modules.workers.infrastructure.models import WorkerModel

__all__ = [
    "AuditLogModel",
    "CustomerModel",
    "FailedLookupModel",
    "InventoryConceptModel",
    "LoginAttemptModel",
    "OrderDamageMarkModel",
    "OrderInventoryItemModel",
    "OrderNotificationModel",
    "OrderStatusHistoryModel",
    "OrderWorkItemModel",
    "PaymentModel",
    "RefreshTokenModel",
    "ServiceOrderModel",
    "UserModel",
    "VehicleModel",
    "WorkerModel",
]
