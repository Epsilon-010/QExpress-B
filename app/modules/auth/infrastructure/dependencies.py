"""Who is calling and what may they do. Routers use `current_user` and `require_role`, never a manual check."""

from collections.abc import Callable
from datetime import timedelta
from typing import Annotated

from fastapi import Depends
from fastapi.security import APIKeyCookie
from sqlalchemy.orm import Session

from app.modules.auth.application.sessions import Authenticate, Login, Logout, RefreshSession, SessionIssuer
from app.modules.auth.domain.session import LoginPolicy, ensure_role
from app.modules.auth.infrastructure.cookies import ACCESS_COOKIE
from app.modules.auth.infrastructure.jwt_codec import JwtAccessTokenCodec
from app.modules.auth.infrastructure.repositories import (
    SqlAlchemyLoginAttemptRepository,
    SqlAlchemyRefreshTokenRepository,
)
from app.modules.users.application.use_cases import UserLookup
from app.modules.users.domain.user import Role, User
from app.modules.users.infrastructure.repository import SqlAlchemyUserRepository
from app.shared.domain.clock import utc_now
from app.shared.infrastructure.config import Settings, get_settings
from app.shared.infrastructure.database import get_session
from app.shared.infrastructure.security.passwords import get_password_hasher
from app.shared.infrastructure.unit_of_work import SqlAlchemyUnitOfWork

SessionDep = Annotated[Session, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_settings)]

# Declared as a security scheme so the OpenAPI document says which routes need a session.
_access_cookie = APIKeyCookie(name=ACCESS_COOKIE, auto_error=False, description="Session cookie set by the login")


def _users(session: Session) -> UserLookup:
    return UserLookup(SqlAlchemyUserRepository(session))


def _codec(settings: Settings) -> JwtAccessTokenCodec:
    return JwtAccessTokenCodec(settings.jwt_secret.get_secret_value())


def _issuer(session: Session, settings: Settings) -> SessionIssuer:
    return SessionIssuer(
        SqlAlchemyRefreshTokenRepository(session),
        _codec(settings),
        utc_now,
        timedelta(minutes=settings.access_token_minutes),
    )


def current_user(
    access_token: Annotated[str | None, Depends(_access_cookie)], session: SessionDep, settings: SettingsDep
) -> User:
    """The active user of the access cookie; answers 401 when there is none or its session was closed."""
    return Authenticate(_users(session), SqlAlchemyRefreshTokenRepository(session), _codec(settings))(access_token)


CurrentUser = Annotated[User, Depends(current_user)]


def require_role(*roles: Role) -> Callable[[User], User]:
    """Dependency that lets only the given roles through; answers 403 to any other authenticated user."""

    def dependency(user: CurrentUser) -> User:
        ensure_role(user.role, roles)
        return user

    return dependency


def get_login(session: SessionDep, settings: SettingsDep) -> Login:
    policy = LoginPolicy(
        max_failures_per_client=settings.login_max_failures_per_client,
        max_failures_per_account=settings.login_max_failures_per_account,
        max_failures_per_address=settings.login_max_failures_per_address,
        window=timedelta(minutes=settings.login_window_minutes),
    )
    return Login(
        uow=SqlAlchemyUnitOfWork(session),
        users=_users(session),
        passwords=get_password_hasher(),
        attempts=SqlAlchemyLoginAttemptRepository(session),
        issuer=_issuer(session, settings),
        policy=policy,
        clock=utc_now,
    )


def get_refresh_session(session: SessionDep, settings: SettingsDep) -> RefreshSession:
    return RefreshSession(
        SqlAlchemyUnitOfWork(session),
        _users(session),
        SqlAlchemyRefreshTokenRepository(session),
        _issuer(session, settings),
        utc_now,
    )


def get_logout(session: SessionDep) -> Logout:
    return Logout(SqlAlchemyUnitOfWork(session), SqlAlchemyRefreshTokenRepository(session), utc_now)
