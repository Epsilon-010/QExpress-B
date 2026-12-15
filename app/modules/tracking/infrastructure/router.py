"""The public tracking page: the only route of the system that shows an order without a session."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response

from app.modules.tracking.application.view_order import ViewTrackedOrder
from app.modules.tracking.infrastructure.dependencies import get_view_tracked_order
from app.modules.tracking.infrastructure.schemas import TrackedOrderOut
from app.shared.infrastructure.http.client import client_ip
from app.shared.infrastructure.http.problems import problem_responses

router = APIRouter(prefix="/tracking", tags=["tracking"])


@router.get("/{token}", responses=problem_responses(404, 429))
def view_tracked_order(
    token: str,
    request: Request,
    response: Response,
    use_case: Annotated[ViewTrackedOrder, Depends(get_view_tracked_order)],
) -> TrackedOrderOut:
    """The order of a private link, read only. An unknown token and a replaced one get the same 404."""
    order = use_case(token, client_ip(request))
    response.headers["Cache-Control"] = "no-store"
    return TrackedOrderOut.from_domain(order)
