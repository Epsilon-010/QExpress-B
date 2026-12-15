"""What the orders module offers to the vehicles module."""

from uuid import UUID

from app.modules.orders.domain.ports import OrderRepository


class OpenOrderLookup:
    """Tells whether a vehicle is in the workshop: its order was neither delivered nor cancelled."""

    def __init__(self, orders: OrderRepository) -> None:
        self._orders = orders

    def has_open_order(self, vehicle_id: UUID) -> bool:
        return self._orders.has_open_order(vehicle_id)
