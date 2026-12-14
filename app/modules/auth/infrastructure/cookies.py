"""The session travels only in cookies that scripts cannot read (`httpOnly`) and other sites cannot send."""

from fastapi import Response

from app.modules.auth.application.sessions import IssuedSession

ACCESS_COOKIE = "access_token"
REFRESH_COOKIE = "refresh_token"
ACCESS_PATH = "/api"
# The refresh token is only sent to the auth routes, never with ordinary API calls.
REFRESH_PATH = "/api/v1/auth"


def set_session_cookies(response: Response, session: IssuedSession, *, secure: bool) -> None:
    for name, value, max_age, path in (
        (ACCESS_COOKIE, session.access_token, session.access_max_age, ACCESS_PATH),
        (REFRESH_COOKIE, session.refresh_token, session.refresh_max_age, REFRESH_PATH),
    ):
        response.set_cookie(name, value, max_age=max_age, path=path, httponly=True, secure=secure, samesite="strict")


def clear_session_cookies(response: Response, *, secure: bool) -> None:
    for name, path in ((ACCESS_COOKIE, ACCESS_PATH), (REFRESH_COOKIE, REFRESH_PATH)):
        response.delete_cookie(name, path=path, httponly=True, secure=secure, samesite="strict")
