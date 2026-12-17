"""Service orders: the reception of a vehicle, its inventory, its damage diagram, its requested work,
its status, the notices to the customer, the payments and the private link of the customer.

Admin and staff use them. Orders, work items and payments are never deleted (they are cancelled
with a reason); a damage mark can be removed while its order is open.
"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query

from app.modules.auth.infrastructure.dependencies import require_role
from app.modules.orders.application.receive_vehicle import ReceiveVehicle
from app.modules.orders.application.use_cases import (
    AddDamageMark,
    AddPayment,
    AddWorkItem,
    CancelNotification,
    CancelPayment,
    ChangeOrderStatus,
    ChangeWorkItemStatus,
    CreateOrder,
    GenerateTrackingLink,
    GetOrder,
    ListInventoryConcepts,
    ListOrders,
    RecordNotification,
    RemoveDamageMark,
    ReplaceInventory,
    UpdateDamageMark,
    UpdateOrder,
    UpdateWorkItem,
)
from app.modules.orders.domain.order import OrderStatus
from app.modules.orders.infrastructure.dependencies import (
    get_add_damage_mark,
    get_add_payment,
    get_add_work_item,
    get_cancel_notification,
    get_cancel_payment,
    get_change_order_status,
    get_change_work_item_status,
    get_create_order,
    get_generate_tracking_link,
    get_get_order,
    get_list_inventory_concepts,
    get_list_orders,
    get_receive_vehicle,
    get_record_notification,
    get_remove_damage_mark,
    get_replace_inventory,
    get_update_damage_mark,
    get_update_order,
    get_update_work_item,
)
from app.modules.orders.infrastructure.schemas import (
    DamageMarkCreate,
    DamageMarkOut,
    DamageMarkUpdate,
    InventoryConceptList,
    InventoryReplace,
    NotificationCancel,
    NotificationCreate,
    OrderCreate,
    OrderOut,
    OrderPage,
    OrderReceive,
    OrderStatusChange,
    OrderUpdate,
    PaymentCancel,
    PaymentCreate,
    WorkItemCreate,
    WorkItemOut,
    WorkItemStatusChange,
    WorkItemUpdate,
)
from app.modules.users.domain.user import Role, User
from app.shared.infrastructure.http.fields import DEFAULT_PAGE_SIZE, PageCursor, PageLimit, SearchText
from app.shared.infrastructure.http.problems import problem_responses

require_office = require_role(Role.ADMIN, Role.STAFF)
Actor = Annotated[User, Depends(require_office)]

router = APIRouter(
    prefix="/orders",
    tags=["orders"],
    dependencies=[Depends(require_office)],
    responses=problem_responses(401, 403),
)
concepts_router = APIRouter(
    prefix="/inventory-concepts",
    tags=["orders"],
    dependencies=[Depends(require_office)],
    responses=problem_responses(401, 403),
)

# Its own address: under `/orders` it would be read as the id of an order.
receptions_router = APIRouter(
    prefix="/receptions",
    tags=["orders"],
    dependencies=[Depends(require_office)],
    responses=problem_responses(401, 403),
)


@concepts_router.get("")
def list_inventory_concepts(
    use_case: Annotated[ListInventoryConcepts, Depends(get_list_inventory_concepts)],
) -> InventoryConceptList:
    """The concepts of the yes/no inventory in use, by section and position."""
    return InventoryConceptList.from_domain(use_case())


@router.get("", responses=problem_responses(404))
def list_orders(  # noqa: PLR0913, PLR0917 - one parameter per filter of the listing
    use_case: Annotated[ListOrders, Depends(get_list_orders)],
    q: SearchText = None,
    status: Annotated[OrderStatus | None, Query(description="Only the orders in this status")] = None,
    customer_id: Annotated[UUID | None, Query(description="Only the orders of this customer")] = None,
    vehicle_id: Annotated[UUID | None, Query(description="Only the orders of this vehicle")] = None,
    limit: PageLimit = DEFAULT_PAGE_SIZE,
    cursor: PageCursor = None,
) -> OrderPage:
    """Orders, the most recently received first.

    `q` is a folio (`8`, `G8` or `G-8`), part of the name of the customer or part of the plates, as the
    listing shows them: a closed order is found by the customer and the vehicle it was closed with.
    """
    page = use_case(q=q, status=status, customer_id=customer_id, vehicle_id=vehicle_id, limit=limit, after=cursor)
    return OrderPage.from_domain(page)


@router.post("", status_code=201, responses=problem_responses(404, 409))
def create_order(
    body: OrderCreate, actor: Actor, use_case: Annotated[CreateOrder, Depends(get_create_order)]
) -> OrderOut:
    """Receive a vehicle. The order starts as `received` with the next folio and the caller as advisor."""
    return OrderOut.from_domain(use_case(actor.id, body.to_command()))


@receptions_router.post("", status_code=201, responses=problem_responses(404, 409))
def receive_vehicle(
    body: OrderReceive, actor: Actor, use_case: Annotated[ReceiveVehicle, Depends(get_receive_vehicle)]
) -> OrderOut:
    """Receive a vehicle, registering the customer and the vehicle that are new. A repeated `request_id` stores once."""
    return OrderOut.from_domain(use_case(actor.id, body.to_command()))


@router.get("/{order_id}", responses=problem_responses(404))
def get_order(order_id: UUID, use_case: Annotated[GetOrder, Depends(get_get_order)]) -> OrderOut:
    return OrderOut.from_domain(use_case(order_id))


@router.patch("/{order_id}", responses=problem_responses(404, 409))
def update_order(
    order_id: UUID, body: OrderUpdate, actor: Actor, use_case: Annotated[UpdateOrder, Depends(get_update_order)]
) -> OrderOut:
    """Change the reception fields. A delivered or cancelled order cannot be edited."""
    return OrderOut.from_domain(use_case(actor.id, order_id, body.to_command()))


@router.put("/{order_id}/inventory", responses=problem_responses(404, 409))
def replace_inventory(
    order_id: UUID,
    body: InventoryReplace,
    actor: Actor,
    use_case: Annotated[ReplaceInventory, Depends(get_replace_inventory)],
) -> OrderOut:
    """Store the whole inventory of the order in one call, replacing the one it had."""
    return OrderOut.from_domain(use_case(actor.id, order_id, body.to_answers()))


@router.post("/{order_id}/damage-marks", status_code=201, responses=problem_responses(404, 409))
def add_damage_mark(
    order_id: UUID,
    body: DamageMarkCreate,
    actor: Actor,
    use_case: Annotated[AddDamageMark, Depends(get_add_damage_mark)],
) -> DamageMarkOut:
    """Mark on the diagram a damage the vehicle already has. A delivered or cancelled order takes no marks."""
    return DamageMarkOut.from_domain(use_case(actor.id, order_id, body.to_command()))


@router.patch("/{order_id}/damage-marks/{mark_id}", responses=problem_responses(404, 409))
def update_damage_mark(
    order_id: UUID,
    mark_id: UUID,
    body: DamageMarkUpdate,
    actor: Actor,
    use_case: Annotated[UpdateDamageMark, Depends(get_update_damage_mark)],
) -> DamageMarkOut:
    """Correct the kind of damage or the note of a mark; its view and its position stay."""
    return DamageMarkOut.from_domain(use_case(actor.id, order_id, mark_id, body.to_command()))


@router.delete("/{order_id}/damage-marks/{mark_id}", status_code=204, responses=problem_responses(404, 409))
def remove_damage_mark(
    order_id: UUID,
    mark_id: UUID,
    actor: Actor,
    use_case: Annotated[RemoveDamageMark, Depends(get_remove_damage_mark)],
) -> None:
    """Take a mark off the diagram. What it was stays in the audit trail."""
    use_case(actor.id, order_id, mark_id)


@router.post("/{order_id}/work-items", status_code=201, responses=problem_responses(404, 409))
def add_work_item(
    order_id: UUID,
    body: WorkItemCreate,
    actor: Actor,
    use_case: Annotated[AddWorkItem, Depends(get_add_work_item)],
) -> WorkItemOut:
    """Add a line to the requested work. It starts as `pending`, in the next position of its order."""
    return WorkItemOut.from_domain(use_case(actor.id, order_id, body.to_command()))


@router.patch("/{order_id}/work-items/{item_id}", responses=problem_responses(404, 409))
def update_work_item(
    order_id: UUID,
    item_id: UUID,
    body: WorkItemUpdate,
    actor: Actor,
    use_case: Annotated[UpdateWorkItem, Depends(get_update_work_item)],
) -> WorkItemOut:
    """Correct a work item or change who does it; a `null` `worker_id` takes the worker off."""
    return WorkItemOut.from_domain(use_case(actor.id, order_id, item_id, body.to_command()))


@router.post("/{order_id}/work-items/{item_id}/status", responses=problem_responses(404, 409))
def change_work_item_status(
    order_id: UUID,
    item_id: UUID,
    body: WorkItemStatusChange,
    actor: Actor,
    use_case: Annotated[ChangeWorkItemStatus, Depends(get_change_work_item_status)],
) -> WorkItemOut:
    """Move a work item forward, reopen a `done` one, or cancel it with a reason. `cancelled` is final."""
    return WorkItemOut.from_domain(use_case(actor.id, order_id, item_id, body.status, body.reason))


@router.post("/{order_id}/status", responses=problem_responses(404, 409))
def change_order_status(
    order_id: UUID,
    body: OrderStatusChange,
    actor: Actor,
    use_case: Annotated[ChangeOrderStatus, Depends(get_change_order_status)],
) -> OrderOut:
    """Move the order in the workshop, deliver it or cancel it with a reason. Each move is a step of its timeline."""
    return OrderOut.from_domain(use_case(actor.id, order_id, body.status, body.note))


@router.post("/{order_id}/notifications", status_code=201, responses=problem_responses(404, 409))
def record_notification(
    order_id: UUID,
    body: NotificationCreate,
    actor: Actor,
    use_case: Annotated[RecordNotification, Depends(get_record_notification)],
) -> OrderOut:
    """Write down that the customer was told the vehicle is ready. A `finished` order becomes `notified`."""
    return OrderOut.from_domain(use_case(actor.id, order_id, body.to_command()))


@router.post("/{order_id}/notifications/{notification_id}/cancel", responses=problem_responses(404, 409))
def cancel_notification(
    order_id: UUID,
    notification_id: UUID,
    body: NotificationCancel,
    actor: Actor,
    use_case: Annotated[CancelNotification, Depends(get_cancel_notification)],
) -> OrderOut:
    """Cancel a notice written down by mistake, with the reason. It stays listed and no longer counts.

    Without any other notice a `notified` order goes back to `finished`.
    """
    return OrderOut.from_domain(use_case(actor.id, order_id, notification_id, body.reason))


@router.post("/{order_id}/payments", status_code=201, responses=problem_responses(404, 409))
def add_payment(
    order_id: UUID,
    body: PaymentCreate,
    actor: Actor,
    use_case: Annotated[AddPayment, Depends(get_add_payment)],
) -> OrderOut:
    """Receive money for the order. The caller is who received it. A repeated `request_id` charges once."""
    return OrderOut.from_domain(use_case(actor.id, order_id, body.to_command()))


@router.post("/{order_id}/payments/{payment_id}/cancel", responses=problem_responses(404, 409))
def cancel_payment(
    order_id: UUID,
    payment_id: UUID,
    body: PaymentCancel,
    actor: Actor,
    use_case: Annotated[CancelPayment, Depends(get_cancel_payment)],
) -> OrderOut:
    """Cancel a payment written down by mistake, with the reason. It stays listed and no longer counts."""
    return OrderOut.from_domain(use_case(actor.id, order_id, payment_id, body.reason))


@router.post("/{order_id}/tracking-link", status_code=201, responses=problem_responses(404))
def generate_tracking_link(
    order_id: UUID, actor: Actor, use_case: Annotated[GenerateTrackingLink, Depends(get_generate_tracking_link)]
) -> OrderOut:
    """Give the order a new private link for the customer. The link it had stops working at once."""
    return OrderOut.from_domain(use_case(actor.id, order_id))
