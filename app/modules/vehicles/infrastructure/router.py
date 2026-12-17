"""The vehicles of the customers. Admin and staff register and edit them."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query

from app.modules.auth.infrastructure.dependencies import require_role
from app.modules.users.domain.user import Role, User
from app.modules.vehicles.application.use_cases import CreateVehicle, GetVehicle, ListVehicles, UpdateVehicle
from app.modules.vehicles.infrastructure.dependencies import (
    get_create_vehicle,
    get_get_vehicle,
    get_list_vehicles,
    get_update_vehicle,
)
from app.modules.vehicles.infrastructure.schemas import VehicleCreate, VehicleOut, VehiclePage, VehicleUpdate
from app.shared.infrastructure.http.fields import DEFAULT_PAGE_SIZE, PageCursor, PageLimit, SearchText
from app.shared.infrastructure.http.problems import problem_responses

require_office = require_role(Role.ADMIN, Role.STAFF)
Actor = Annotated[User, Depends(require_office)]

router = APIRouter(
    prefix="/vehicles",
    tags=["vehicles"],
    dependencies=[Depends(require_office)],
    responses=problem_responses(401, 403),
)


@router.get("", responses=problem_responses(404))
def list_vehicles(
    use_case: Annotated[ListVehicles, Depends(get_list_vehicles)],
    customer_id: Annotated[UUID | None, Query(description="Only the vehicles of this customer")] = None,
    q: SearchText = None,
    limit: PageLimit = DEFAULT_PAGE_SIZE,
    cursor: PageCursor = None,
) -> VehiclePage:
    """Vehicles by brand and model. `q` looks inside "brand model", the plates and the VIN."""
    return VehiclePage.from_domain(use_case(customer_id=customer_id, q=q, limit=limit, after=cursor))


@router.post("", status_code=201, responses=problem_responses(404, 409))
def create_vehicle(
    body: VehicleCreate, actor: Actor, use_case: Annotated[CreateVehicle, Depends(get_create_vehicle)]
) -> VehicleOut:
    return VehicleOut.from_domain(use_case(actor.id, body.to_command()))


@router.get("/{vehicle_id}", responses=problem_responses(404))
def get_vehicle(vehicle_id: UUID, use_case: Annotated[GetVehicle, Depends(get_get_vehicle)]) -> VehicleOut:
    return VehicleOut.from_domain(use_case(vehicle_id))


@router.patch("/{vehicle_id}", responses=problem_responses(404, 409))
def update_vehicle(
    vehicle_id: UUID,
    body: VehicleUpdate,
    actor: Actor,
    use_case: Annotated[UpdateVehicle, Depends(get_update_vehicle)],
) -> VehicleOut:
    return VehicleOut.from_domain(use_case(actor.id, vehicle_id, body.to_command()))
