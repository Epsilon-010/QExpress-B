"""Users of the system. Every route is for admins only."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends

from app.modules.auth.infrastructure.dependencies import require_role
from app.modules.users.application.use_cases import CreateUser, DeleteUser, GetUser, ListUsers, UpdateUser
from app.modules.users.domain.user import Role, User
from app.modules.users.infrastructure.dependencies import (
    get_create_user,
    get_delete_user,
    get_get_user,
    get_list_users,
    get_update_user,
)
from app.modules.users.infrastructure.schemas import UserCreate, UserOut, UserPage, UserUpdate
from app.shared.infrastructure.http.fields import DEFAULT_PAGE_SIZE, PageCursor, PageLimit
from app.shared.infrastructure.http.problems import problem_responses

require_admin = require_role(Role.ADMIN)
Admin = Annotated[User, Depends(require_admin)]

router = APIRouter(
    prefix="/users", tags=["users"], dependencies=[Depends(require_admin)], responses=problem_responses(401, 403)
)


@router.get("", responses=problem_responses(404))
def list_users(
    use_case: Annotated[ListUsers, Depends(get_list_users)],
    limit: PageLimit = DEFAULT_PAGE_SIZE,
    cursor: PageCursor = None,
) -> UserPage:
    return UserPage.from_domain(use_case(limit=limit, after=cursor))


@router.post("", status_code=201, responses=problem_responses(409))
def create_user(body: UserCreate, admin: Admin, use_case: Annotated[CreateUser, Depends(get_create_user)]) -> UserOut:
    return UserOut.from_domain(use_case(admin.id, body.to_command()))


@router.get("/{user_id}", responses=problem_responses(404))
def get_user(user_id: UUID, use_case: Annotated[GetUser, Depends(get_get_user)]) -> UserOut:
    return UserOut.from_domain(use_case(user_id))


@router.patch("/{user_id}", responses=problem_responses(404, 409))
def update_user(
    user_id: UUID, body: UserUpdate, admin: Admin, use_case: Annotated[UpdateUser, Depends(get_update_user)]
) -> UserOut:
    return UserOut.from_domain(use_case(admin.id, user_id, body.to_command()))


@router.delete("/{user_id}", status_code=204, responses=problem_responses(404, 409))
def delete_user(user_id: UUID, admin: Admin, use_case: Annotated[DeleteUser, Depends(get_delete_user)]) -> None:
    use_case(admin.id, user_id)
