"""Schemathesis: every route must behave as its OpenAPI schema says.

Whenever Schemathesis sends the session cookie, its made-up value is replaced by the session of a
real admin, so the protected routes are exercised past the permission check. The calls it makes
without the cookie stay as they are and must be refused.
"""

from datetime import timedelta
from uuid import UUID

import schemathesis
from hypothesis import HealthCheck, settings
from sqlalchemy import Engine
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.main import create_app
from app.modules.auth.domain.session import AccessClaims
from app.modules.auth.infrastructure.cookies import ACCESS_COOKIE
from app.modules.auth.infrastructure.jwt_codec import JwtAccessTokenCodec
from app.modules.auth.infrastructure.models import RefreshTokenModel
from app.modules.users.domain.user import Role
from app.modules.users.infrastructure.models import UserModel
from app.shared.domain.clock import utc_now
from app.shared.infrastructure.config import get_settings
from app.shared.infrastructure.database import get_session

_app = create_app(get_settings().model_copy(update={"environment": "test", "requests_per_minute": 1_000_000}))
schema = schemathesis.openapi.from_asgi("/openapi.json", _app)

ADMIN_ID = UUID("5b8f5a3e-7d0c-4c5e-9a55-0d2f3c1b7e10")
SESSION_ID = UUID("0c2f9d5e-3b1a-4f6d-8e77-6a1b2c3d4e5f")


def _admin_access_token(session: Session) -> str:
    """Make sure the admin exists and return a fresh access token for it."""
    session.execute(
        insert(UserModel)
        .values(
            id=ADMIN_ID, name="Admin 1", email="admin1@example.com", password_hash="not-a-hash", role=Role.ADMIN.value
        )
        .on_conflict_do_nothing()
    )
    # The access token only works while the session it belongs to is open.
    session.execute(
        insert(RefreshTokenModel)
        .values(
            id=SESSION_ID,
            user_id=ADMIN_ID,
            family_id=SESSION_ID,
            token_hash="not-a-hash",
            session_version=1,
            expires_at=utc_now() + timedelta(days=1),
        )
        .on_conflict_do_nothing()
    )
    session.commit()
    claims = AccessClaims(user_id=ADMIN_ID, role=Role.ADMIN, session_version=1, session_id=SESSION_ID)
    codec = JwtAccessTokenCodec(get_settings().jwt_secret.get_secret_value())
    return codec.encode(claims, utc_now() + timedelta(minutes=5))


@schema.parametrize()
# The text patterns of the inputs make Hypothesis discard many candidates before it finds valid ones.
# That health check measures generation speed, not the API, and it made this test fail at random.
@settings(
    max_examples=25,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.filter_too_much],
)
def test_api_matches_its_contract(
    case: schemathesis.Case,  # type: ignore[type-arg]
    engine: Engine,
    clean_database: None,
) -> None:
    with Session(engine, expire_on_commit=False) as session:
        _app.dependency_overrides[get_session] = lambda: session
        if case.cookies and ACCESS_COOKIE in case.cookies:
            case.cookies[ACCESS_COOKIE] = _admin_access_token(session)
        case.call_and_validate()
