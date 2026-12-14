"""Sessions: log in, renew, log out and read the current user."""

from typing import Annotated

from fastapi import APIRouter, Cookie, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from app.modules.auth.application.sessions import Login, Logout, RefreshSession
from app.modules.auth.domain.errors import SessionExpiredError
from app.modules.auth.infrastructure.cookies import REFRESH_COOKIE, clear_session_cookies, set_session_cookies
from app.modules.auth.infrastructure.dependencies import (
    CurrentUser,
    SettingsDep,
    get_login,
    get_logout,
    get_refresh_session,
)
from app.modules.users.domain.user import MAX_PASSWORD_LENGTH
from app.modules.users.infrastructure.schemas import Email, UserOut
from app.shared.infrastructure.http.problems import domain_error_response, problem_responses

router = APIRouter(prefix="/auth", tags=["auth"])

# Read straight from the cookie and kept out of the OpenAPI parameters: clients never send it by hand.
RefreshCookie = Annotated[str | None, Cookie(alias=REFRESH_COOKIE, include_in_schema=False)]


class LoginIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: Email
    password: str = Field(min_length=1, max_length=MAX_PASSWORD_LENGTH)


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


@router.post("/login", responses=problem_responses(401, 429))
def login(
    body: LoginIn,
    request: Request,
    response: Response,
    settings: SettingsDep,
    use_case: Annotated[Login, Depends(get_login)],
) -> UserOut:
    session = use_case(email=body.email, password=body.password, client_ip=_client_ip(request))
    set_session_cookies(response, session, secure=settings.cookie_secure)
    return UserOut.from_domain(session.user)


@router.post("/refresh", response_model=UserOut, responses=problem_responses(401))
def refresh(
    response: Response,
    settings: SettingsDep,
    use_case: Annotated[RefreshSession, Depends(get_refresh_session)],
    refresh_token: RefreshCookie = None,
) -> UserOut | Response:
    try:
        session = use_case(refresh_token)
    except SessionExpiredError as error:
        # The browser must also forget the dead session, so this answer carries cookies of its own.
        expired = domain_error_response(error)
        clear_session_cookies(expired, secure=settings.cookie_secure)
        return expired
    set_session_cookies(response, session, secure=settings.cookie_secure)
    return UserOut.from_domain(session.user)


@router.post("/logout", status_code=204)
def logout(
    response: Response,
    settings: SettingsDep,
    use_case: Annotated[Logout, Depends(get_logout)],
    refresh_token: RefreshCookie = None,
) -> None:
    use_case(refresh_token)
    clear_session_cookies(response, secure=settings.cookie_secure)


@router.get("/me", responses=problem_responses(401))
def me(user: CurrentUser) -> UserOut:
    return UserOut.from_domain(user)
