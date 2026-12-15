"""Service orders: the reception of a vehicle and its inventory. Admin and staff use them; nothing is deleted."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query

from app.modules.auth.infrastructure.dependencies import require_role
from app.modules.orders.application.use_cases import (
    CreateOrder,
    GetOrder,
    ListInventoryConcepts,
    ListOrders,
    ReplaceInventory,
    UpdateOrder,
)
from app.modules.orders.domain.order import OrderStatus
from app.modules.orders.infrastructure.dependencies import (
    get_create_order,
    get_get_order,
    get_list_inventory_concepts,
    get_list_orders,
    get_replace_inventory,
    get_update_order,
)
from app.modules.orders.infrastructure.schemas import (
    InventoryConceptList,
    InventoryReplace,
    OrderCreate,
    OrderOut,
    OrderPage,
    OrderUpdate,
)
from app.modules.users.domain.user import Role, User
from app.shared.infrastructure.http.fields import DEFAULT_PAGE_SIZE, PageLimit, PageOffset, SearchText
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


@concepts_router.get("")
def list_inventory_concepts(
    use_case: Annotated[ListInventoryConcepts, Depends(get_list_inventory_concepts)],
) -> InventoryConceptList:
    """The concepts of the yes/no inventory in use, by section, subsection and position."""
    return InventoryConceptList.from_domain(use_case())


@router.get("")
def list_orders(  # noqa: PLR0913, PLR0917 - one parameter per filter of the listing
    use_case: Annotated[ListOrders, Depends(get_list_orders)],
    q: SearchText = None,
    status: Annotated[OrderStatus | None, Query(description="Only the orders in this status")] = None,
    customer_id: Annotated[UUID | None, Query(description="Only the orders of this customer")] = None,
    vehicle_id: Annotated[UUID | None, Query(description="Only the orders of this vehicle")] = None,
    limit: PageLimit = DEFAULT_PAGE_SIZE,
    offset: PageOffset = 0,
) -> OrderPage:
    """Orders, the most recently received first. `q` is a folio number, part of the customer's name or of the plates."""
    page = use_case(q=q, status=status, customer_id=customer_id, vehicle_id=vehicle_id, limit=limit, offset=offset)
    return OrderPage.from_domain(page)


@router.post("", status_code=201, responses=problem_responses(404, 409))
def create_order(
    body: OrderCreate, actor: Actor, use_case: Annotated[CreateOrder, Depends(get_create_order)]
) -> OrderOut:
    """Receive a vehicle. The order starts as `received` with the next folio and the caller as advisor."""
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
