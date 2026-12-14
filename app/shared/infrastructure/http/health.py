from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.shared.infrastructure.database import get_session
from app.shared.infrastructure.http.problems import problem, problem_schema

router = APIRouter(tags=["health"])


class Health(BaseModel):
    status: Literal["ok"]


@router.get(
    "/health",
    responses={503: {"description": "The database is not available", "content": problem_schema()}},
)
def health(session: Annotated[Session, Depends(get_session)]) -> Health:
    try:
        session.execute(text("SELECT 1"))
    except SQLAlchemyError as error:
        raise problem(503, "The database is not available") from error
    return Health(status="ok")
