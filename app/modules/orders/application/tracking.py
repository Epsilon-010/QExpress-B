"""What the orders module offers to the public tracking page."""

from app.modules.orders.application.parties import PartiesLookup
from app.modules.orders.domain.ports import CustomerDirectory, OrderRepository, VehicleDirectory
from app.modules.orders.domain.tracked_order import (
    TrackedDamage,
    TrackedOrder,
    TrackedStep,
    TrackedVehicle,
    TrackedWork,
)
from app.modules.orders.domain.tracking import is_tracking_token


class TrackedOrderLookup:
    """Finds the order of a private link and keeps only what its holder may see."""

    def __init__(self, orders: OrderRepository, customers: CustomerDirectory, vehicles: VehicleDirectory) -> None:
        self._orders = orders
        self._parties = PartiesLookup(customers, vehicles)

    def find(self, token: str) -> TrackedOrder | None:
        order = self._orders.find_by_tracking_token(token) if is_tracking_token(token) else None
        if order is None:
            return None
        vehicle = self._parties.of(order).vehicle
        return TrackedOrder(
            folio_number=order.folio_number,
            status=order.status,
            received_at=order.received_at,
            promised_at=order.promised_at,
            delivered_at=order.delivered_at,
            vehicle=TrackedVehicle(
                brand=vehicle.brand, model=vehicle.model, color=vehicle.color, plates=vehicle.plates
            ),
            work=[TrackedWork(item.description, item.status) for item in self._orders.work_items(order.id)],
            damage=[
                TrackedDamage(mark.view, mark.x, mark.y, mark.damage_type)
                for mark in self._orders.damage_marks(order.id)
            ],
            timeline=[
                TrackedStep(change.to_status, change.changed_at) for change in self._orders.status_history(order.id)
            ],
        )
