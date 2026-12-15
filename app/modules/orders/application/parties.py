from collections.abc import Mapping, Sequence
from uuid import UUID

from app.modules.orders.domain.order import ServiceOrder
from app.modules.orders.domain.parties import OrderParties
from app.modules.orders.domain.ports import CustomerDirectory, VehicleDirectory


class PartiesLookup:
    """The customer and the vehicle each order shows: the ones it kept when it was closed, or today's."""

    def __init__(self, customers: CustomerDirectory, vehicles: VehicleDirectory) -> None:
        self._customers = customers
        self._vehicles = vehicles

    def of(self, order: ServiceOrder) -> OrderParties:
        return self.of_many([order])[order.id]

    def of_many(self, orders: Sequence[ServiceOrder]) -> Mapping[UUID, OrderParties]:
        live = [order for order in orders if order.closed_with is None]
        customers = {c.id: c for c in self._customers.find_many({order.customer_id for order in live})}
        vehicles = {v.id: v for v in self._vehicles.find_many({order.vehicle_id for order in live})}
        return {
            order.id: order.closed_with or OrderParties.of(customers[order.customer_id], vehicles[order.vehicle_id])
            for order in orders
        }
