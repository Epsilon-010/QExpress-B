"""The workers catalog. Admin and staff manage it; workers themselves never log in."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query

from app.modules.auth.infrastructure.dependencies import require_role
from app.modules.users.domain.user import Role, User
from app.modules.workers.application.use_cases import CreateWorker, GetWorker, ListWorkers, UpdateWorker
from app.modules.workers.infrastructure.dependencies import (
    get_create_worker,
    get_get_worker,
    get_list_workers,
    get_update_worker,
)
from app.modules.workers.infrastructure.schemas import WorkerCreate, WorkerOut, WorkerPage, WorkerUpdate
from app.shared.infrastructure.http.fields import DEFAULT_PAGE_SIZE, PageCursor, PageLimit
from app.shared.infrastructure.http.problems import problem_responses

require_office = require_role(Role.ADMIN, Role.STAFF)
Actor = Annotated[User, Depends(require_office)]

router = APIRouter(
    prefix="/workers", tags=["workers"], dependencies=[Depends(require_office)], responses=problem_responses(401, 403)
)


@router.get("", responses=problem_responses(404))
def list_workers(
    use_case: Annotated[ListWorkers, Depends(get_list_workers)],
    active: Annotated[
        bool | None, Query(description="Only the active (true) or only the inactive (false) ones")
    ] = None,
    limit: PageLimit = DEFAULT_PAGE_SIZE,
    cursor: PageCursor = None,
) -> WorkerPage:
    return WorkerPage.from_domain(use_case(active=active, limit=limit, after=cursor))


@router.post("", status_code=201)
def create_worker(
    body: WorkerCreate, actor: Actor, use_case: Annotated[CreateWorker, Depends(get_create_worker)]
) -> WorkerOut:
    return WorkerOut.from_domain(use_case(actor.id, body.to_command()))


@router.get("/{worker_id}", responses=problem_responses(404))
def get_worker(worker_id: UUID, use_case: Annotated[GetWorker, Depends(get_get_worker)]) -> WorkerOut:
    return WorkerOut.from_domain(use_case(worker_id))


@router.patch("/{worker_id}", responses=problem_responses(404))
def update_worker(
    worker_id: UUID, body: WorkerUpdate, actor: Actor, use_case: Annotated[UpdateWorker, Depends(get_update_worker)]
) -> WorkerOut:
    return WorkerOut.from_domain(use_case(actor.id, worker_id, body.to_command()))
