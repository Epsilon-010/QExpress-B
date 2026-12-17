"""The audit trail. Only admins read it, and no route writes it: entries are saved with the change they describe."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query

from app.modules.audit.application.list_entries import ListAuditEntries
from app.modules.audit.domain.audit import AuditAction, AuditQuery
from app.modules.audit.infrastructure.dependencies import get_list_audit_entries
from app.modules.audit.infrastructure.schemas import AuditPage
from app.modules.auth.infrastructure.dependencies import require_role
from app.modules.users.domain.user import Role
from app.shared.infrastructure.http.fields import DEFAULT_PAGE_SIZE, OPTIONAL_TEXT_PATTERN, PageCursor, PageLimit
from app.shared.infrastructure.http.problems import problem_responses

MAX_ENTITY_TYPE_LENGTH = 50

router = APIRouter(
    prefix="/audit-log",
    tags=["audit"],
    dependencies=[Depends(require_role(Role.ADMIN))],
    responses=problem_responses(401, 403),
)

EntityType = Annotated[
    str | None,
    Query(
        min_length=1,
        max_length=MAX_ENTITY_TYPE_LENGTH,
        pattern=OPTIONAL_TEXT_PATTERN,
        description="Only the changes to this kind of record, for example `service_order`",
    ),
]


@router.get("", responses=problem_responses(404))
def list_audit_entries(  # noqa: PLR0913, PLR0917 - one parameter per filter of the listing
    use_case: Annotated[ListAuditEntries, Depends(get_list_audit_entries)],
    user_id: Annotated[UUID | None, Query(description="Only the changes made by this user")] = None,
    action: Annotated[AuditAction | None, Query(description="Only this kind of change")] = None,
    entity_type: EntityType = None,
    order_id: Annotated[UUID | None, Query(description="Only the changes to this order and what it holds")] = None,
    limit: PageLimit = DEFAULT_PAGE_SIZE,
    cursor: PageCursor = None,
) -> AuditPage:
    """The changes made in the system, the newest first."""
    query = AuditQuery(user_id=user_id, action=action, entity_type=entity_type, order_id=order_id)
    return AuditPage.from_domain(use_case(query, limit=limit, after=cursor))
