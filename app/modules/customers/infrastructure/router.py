"""The customers of the workshop. Admin and staff register and edit them."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends

from app.modules.auth.infrastructure.dependencies import require_role
from app.modules.customers.application.use_cases import CreateCustomer, GetCustomer, ListCustomers, UpdateCustomer
from app.modules.customers.infrastructure.dependencies import (
    get_create_customer,
    get_get_customer,
    get_list_customers,
    get_update_customer,
)
from app.modules.customers.infrastructure.schemas import CustomerCreate, CustomerOut, CustomerPage, CustomerUpdate
from app.modules.users.domain.user import Role, User
from app.shared.infrastructure.http.fields import DEFAULT_PAGE_SIZE, PageCursor, PageLimit, SearchText
from app.shared.infrastructure.http.problems import problem_responses

require_office = require_role(Role.ADMIN, Role.STAFF)
Actor = Annotated[User, Depends(require_office)]

router = APIRouter(
    prefix="/customers",
    tags=["customers"],
    dependencies=[Depends(require_office)],
    responses=problem_responses(401, 403),
)


@router.get("", responses=problem_responses(404))
def list_customers(
    use_case: Annotated[ListCustomers, Depends(get_list_customers)],
    q: SearchText = None,
    limit: PageLimit = DEFAULT_PAGE_SIZE,
    cursor: PageCursor = None,
) -> CustomerPage:
    """Customers by name. `q` looks inside the name and the RFC, or inside the phone when it is written like one."""
    return CustomerPage.from_domain(use_case(q=q, limit=limit, after=cursor))


@router.post("", status_code=201)
def create_customer(
    body: CustomerCreate, actor: Actor, use_case: Annotated[CreateCustomer, Depends(get_create_customer)]
) -> CustomerOut:
    return CustomerOut.from_domain(use_case(actor.id, body.to_command()))


@router.get("/{customer_id}", responses=problem_responses(404))
def get_customer(customer_id: UUID, use_case: Annotated[GetCustomer, Depends(get_get_customer)]) -> CustomerOut:
    return CustomerOut.from_domain(use_case(customer_id))


@router.patch("/{customer_id}", responses=problem_responses(404))
def update_customer(
    customer_id: UUID,
    body: CustomerUpdate,
    actor: Actor,
    use_case: Annotated[UpdateCustomer, Depends(get_update_customer)],
) -> CustomerOut:
    return CustomerOut.from_domain(use_case(actor.id, customer_id, body.to_command()))
