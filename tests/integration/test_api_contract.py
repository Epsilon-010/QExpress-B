"""Schemathesis: every route must behave as its OpenAPI schema says."""

import schemathesis
from hypothesis import HealthCheck, settings
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.main import create_app
from app.shared.infrastructure.config import get_settings
from app.shared.infrastructure.database import get_session

_app = create_app(get_settings())
schema = schemathesis.openapi.from_asgi("/openapi.json", _app)


@schema.parametrize()
@settings(max_examples=25, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
def test_api_matches_its_contract(
    case: schemathesis.Case,  # type: ignore[type-arg]
    engine: Engine,
) -> None:
    with Session(engine, expire_on_commit=False) as session:
        _app.dependency_overrides[get_session] = lambda: session
        case.call_and_validate()
