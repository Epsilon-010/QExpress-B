import hashlib
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import jwt
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.main import create_app
from app.modules.auth.domain.session import AccessClaims
from app.modules.auth.infrastructure.jwt_codec import JwtAccessTokenCodec
from app.modules.auth.infrastructure.models import LoginAttemptModel, RefreshTokenModel
from app.modules.users.domain.user import Role, User
from app.shared.infrastructure.config import Settings
from app.shared.infrastructure.database import get_session
from tests.conftest import BASE_URL
from tests.integration.modules.support import (
    ADMIN_EMAIL,
    PASSWORD,
    STAFF_EMAIL,
    USER_FIELDS,
    count,
    login,
    problem,
    set_cookies,
    store_user,
)

AUTH = "/api/v1/auth"
INVALID = problem(401, "Unauthorized", "Invalid email or password")
EXPIRED = problem(401, "Unauthorized", "Session expired")


def _tokens(session: Session) -> list[RefreshTokenModel]:
    statement = select(RefreshTokenModel).order_by(RefreshTokenModel.created_at, RefreshTokenModel.id)
    return list(session.scalars(statement.execution_options(populate_existing=True)))


def _assert_cleared(response_cookies: dict[str, object]) -> None:
    assert set(response_cookies) == {"access_token", "refresh_token"}
    for name, path in (("access_token", "/api"), ("refresh_token", "/api/v1/auth")):
        cookie = response_cookies[name]
        assert cookie.value == ""  # type: ignore[attr-defined]  # Morsel
        assert (cookie["max-age"], cookie["path"]) == ("0", path)  # type: ignore[index]  # Morsel


def test_a_login_answers_the_user_and_sets_both_cookies_out_of_reach_of_scripts(
    client: TestClient, admin: User, session: Session, settings: Settings
) -> None:
    response = login(client, "  ADMIN1@example.com ")

    assert response.status_code == 200
    assert set(response.json()) == USER_FIELDS
    assert response.json() | {"created_at": None} == {
        "id": str(admin.id),
        "name": "Admin 1",
        "email": ADMIN_EMAIL,
        "role": "admin",
        "is_active": True,
        "created_at": None,
    }
    cookies = set_cookies(response)
    assert set(cookies) == {"access_token", "refresh_token"}
    access, refresh = cookies["access_token"], cookies["refresh_token"]
    assert (access["path"], access["max-age"]) == ("/api", "900")
    assert (refresh["path"], refresh["max-age"]) == ("/api/v1/auth", str(7 * 24 * 3600))
    for cookie in (access, refresh):
        assert cookie["httponly"] is True
        assert cookie["secure"] is True
        assert cookie["samesite"] == "strict"
        assert cookie["domain"] == ""
        assert cookie.value not in response.text

    claims = jwt.decode(access.value, settings.jwt_secret.get_secret_value(), algorithms=["HS256"])
    assert set(claims) == {"sub", "role", "sv", "sid", "exp", "jti"}
    assert (claims["sub"], claims["role"], claims["sv"]) == (str(admin.id), "admin", 1)
    expires_in = claims["exp"] - datetime.now(UTC).timestamp()
    assert 14 * 60 < expires_in <= 15 * 60

    [stored] = _tokens(session)
    assert stored.token_hash == hashlib.sha256(refresh.value.encode()).hexdigest()
    assert len(refresh.value) >= 64
    assert (stored.user_id, stored.session_version, stored.rotated_at, stored.revoked_at) == (admin.id, 1, None, None)
    assert (stored.id.version, stored.family_id.version) == (4, 4)
    assert claims["sid"] == str(stored.family_id)
    lifetime = stored.expires_at - datetime.now(UTC)
    assert timedelta(days=6, hours=23) < lifetime <= timedelta(days=7)
    assert count(session, LoginAttemptModel) == 0


def test_a_login_forgets_the_expired_sessions_and_keeps_the_open_ones(
    client: TestClient, staff: User, session: Session, new_client: Callable[..., TestClient]
) -> None:
    for browser in (client, new_client()):
        assert login(browser, STAFF_EMAIL).status_code == 200
    expired, still_open = _tokens(session)
    expired.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    session.commit()

    assert login(new_client(), STAFF_EMAIL).status_code == 200

    kept = {token.id for token in _tokens(session)}
    assert expired.id not in kept
    assert still_open.id in kept
    assert len(kept) == 2


def test_a_staff_session_lasts_twelve_hours(client: TestClient, staff: User, session: Session) -> None:
    response = login(client, STAFF_EMAIL)

    assert response.status_code == 200
    assert set_cookies(response)["refresh_token"]["max-age"] == str(12 * 3600)
    [stored] = _tokens(session)
    assert timedelta(hours=11) < stored.expires_at - datetime.now(UTC) <= timedelta(hours=12)


def test_cookies_are_not_marked_secure_when_the_setting_turns_it_off(
    settings: Settings, session: Session, admin: User
) -> None:
    app = create_app(settings.model_copy(update={"cookie_secure": False}))
    app.dependency_overrides[get_session] = lambda: session

    with TestClient(app, base_url="http://testserver") as client:
        response = login(client, ADMIN_EMAIL)
        me = client.get(f"{AUTH}/me")

    assert all(cookie["secure"] == "" for cookie in set_cookies(response).values())
    assert all(cookie["httponly"] is True for cookie in set_cookies(response).values())
    assert me.status_code == 200


def test_a_wrong_email_a_wrong_password_and_an_inactive_user_get_the_same_answer(
    client: TestClient, admin: User, session: Session
) -> None:
    store_user(session, "inactive1@example.com", is_active=False)

    answers = [
        login(client, "nobody@example.com"),
        login(client, ADMIN_EMAIL, "wrong-password"),
        login(client, "inactive1@example.com"),
    ]

    for response in answers:
        assert response.status_code == 401
        assert response.headers["content-type"] == "application/problem+json"
        assert response.json() == INVALID
        assert set_cookies(response) == {}
    assert _tokens(session) == []
    keys = sorted(session.scalars(select(LoginAttemptModel.key)))
    emails = ("nobody@example.com", ADMIN_EMAIL, "inactive1@example.com")
    by_email = [f"{scope}{email}" for email in emails for scope in ("client:testclient:", "account:")]
    assert keys == sorted(by_email + ["address:testclient"] * 3)


def test_the_sixth_failed_login_from_a_client_is_a_429_while_another_client_still_logs_in(
    client: TestClient, admin: User, session: Session, new_client: Callable[..., TestClient]
) -> None:
    for _ in range(5):
        assert login(client, ADMIN_EMAIL, "wrong-password").status_code == 401

    sixth = login(client, ADMIN_EMAIL, "wrong-password")
    correct_password = login(client, ADMIN_EMAIL)
    elsewhere = login(new_client("203.0.113.9"), ADMIN_EMAIL)

    assert sixth.status_code == 429
    assert sixth.headers["content-type"] == "application/problem+json"
    assert sixth.json() == problem(429, "Too Many Requests", "Too many attempts; try again later")
    assert correct_password.status_code == 429
    assert set_cookies(correct_password) == {}
    assert elsewhere.status_code == 200
    # Five failures, each counted for the client, the account and the address.
    assert count(session, LoginAttemptModel) == 15


def test_successful_logins_are_never_counted(client: TestClient, admin: User, session: Session) -> None:
    for _ in range(7):
        assert login(client, ADMIN_EMAIL).status_code == 200

    assert count(session, LoginAttemptModel) == 0


@pytest.mark.parametrize(
    "body",
    [
        {"email": ADMIN_EMAIL},
        {"email": "not-an-email", "password": PASSWORD},
        {"email": ADMIN_EMAIL, "password": PASSWORD, "remember": True},
        {"email": ADMIN_EMAIL, "password": ""},
    ],
)
def test_a_malformed_login_is_a_422_and_is_not_counted(
    client: TestClient, admin: User, session: Session, body: dict[str, object]
) -> None:
    response = client.post(f"{AUTH}/login", json=body)

    assert response.status_code == 422
    assert PASSWORD not in response.text
    assert count(session, LoginAttemptModel) == 0


def test_me_answers_the_current_user(admin_client: TestClient, admin: User) -> None:
    response = admin_client.get(f"{AUTH}/me")

    assert response.status_code == 200
    assert set(response.json()) == USER_FIELDS
    assert (response.json()["id"], response.json()["email"]) == (str(admin.id), ADMIN_EMAIL)


def test_me_without_a_valid_access_cookie_is_a_401(
    client: TestClient, admin: User, settings: Settings, new_client: Callable[..., TestClient]
) -> None:
    claims = AccessClaims(user_id=admin.id, role=Role.ADMIN, session_version=1, session_id=uuid4())
    now = datetime.now(UTC)
    expired = JwtAccessTokenCodec(settings.jwt_secret.get_secret_value()).encode(claims, now - timedelta(seconds=1))
    forged = JwtAccessTokenCodec("another-secret-of-at-least-32-chars!").encode(claims, now + timedelta(minutes=5))
    unsigned = jwt.encode({"sub": str(admin.id), "role": "admin", "sv": 1}, key="", algorithm="none")
    never_opened = JwtAccessTokenCodec(settings.jwt_secret.get_secret_value()).encode(
        claims, now + timedelta(minutes=5)
    )

    answers = [client.get(f"{AUTH}/me")]
    # `never_opened` is authentic and not expired, but no login opened its session.
    for token in (never_opened, expired, forged, unsigned, "not-a-jwt", never_opened[:-2]):
        other = new_client()
        other.cookies.set("access_token", token)
        answers.append(other.get(f"{AUTH}/me"))

    for response in answers:
        assert response.status_code == 401
        assert response.headers["content-type"] == "application/problem+json"
        assert response.json() == problem(401, "Unauthorized", "Not authenticated")


def test_a_refresh_rotates_the_token_and_keeps_the_session_working(
    admin_client: TestClient, admin: User, session: Session
) -> None:
    first = admin_client.cookies.get("refresh_token")

    response = admin_client.post(f"{AUTH}/refresh")

    assert response.status_code == 200
    assert (response.json()["id"], set(response.json())) == (str(admin.id), USER_FIELDS)
    cookies = set_cookies(response)
    assert set(cookies) == {"access_token", "refresh_token"}
    assert cookies["refresh_token"].value != first
    assert (cookies["refresh_token"]["path"], cookies["access_token"]["path"]) == ("/api/v1/auth", "/api")
    old, new = _tokens(session)
    assert old.rotated_at is not None
    assert old.revoked_at is None
    assert (new.family_id, new.rotated_at, new.revoked_at) == (old.family_id, None, None)
    assert new.token_hash == hashlib.sha256(cookies["refresh_token"].value.encode()).hexdigest()
    assert admin_client.get(f"{AUTH}/me").status_code == 200
    assert admin_client.post(f"{AUTH}/refresh").status_code == 200


def test_reusing_a_rotated_refresh_token_revokes_the_whole_family(
    admin_client: TestClient, session: Session, new_client: Callable[..., TestClient]
) -> None:
    stolen = admin_client.cookies.get("refresh_token")
    assert stolen is not None
    assert admin_client.post(f"{AUTH}/refresh").status_code == 200
    thief = new_client()
    thief.cookies.set("refresh_token", stolen)

    reused = thief.post(f"{AUTH}/refresh")

    assert reused.status_code == 401
    assert reused.headers["content-type"] == "application/problem+json"
    assert reused.json() == EXPIRED
    _assert_cleared(set_cookies(reused))  # type: ignore[arg-type]  # Morsel mapping
    assert all(token.revoked_at is not None for token in _tokens(session))
    legitimate = admin_client.post(f"{AUTH}/refresh")
    assert legitimate.status_code == 401
    assert legitimate.json() == EXPIRED
    assert len(_tokens(session)) == 2


def test_a_refresh_without_a_known_token_is_a_401_that_clears_the_cookies(
    client: TestClient, new_client: Callable[..., TestClient], session: Session
) -> None:
    unknown = new_client()
    unknown.cookies.set("refresh_token", "not-a-known-token")

    for response in (client.post(f"{AUTH}/refresh"), unknown.post(f"{AUTH}/refresh")):
        assert response.status_code == 401
        assert response.json() == EXPIRED
        _assert_cleared(set_cookies(response))  # type: ignore[arg-type]  # Morsel mapping
    assert _tokens(session) == []


def test_an_expired_refresh_token_is_a_401(admin_client: TestClient, session: Session) -> None:
    [stored] = _tokens(session)
    stored.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    session.commit()

    response = admin_client.post(f"{AUTH}/refresh")

    assert response.status_code == 401
    assert response.json() == EXPIRED
    assert len(_tokens(session)) == 1


def test_logout_revokes_the_session_and_clears_the_cookies(admin_client: TestClient, session: Session) -> None:
    refresh_token = admin_client.cookies.get("refresh_token")
    access_token = admin_client.cookies.get("access_token")
    assert refresh_token is not None
    assert access_token is not None

    response = admin_client.post(f"{AUTH}/logout")

    assert response.status_code == 204
    assert response.content == b""
    _assert_cleared(set_cookies(response))  # type: ignore[arg-type]  # Morsel mapping
    assert admin_client.cookies.get("access_token") is None
    assert admin_client.cookies.get("refresh_token") is None
    [stored] = _tokens(session)
    assert stored.revoked_at is not None
    assert admin_client.get(f"{AUTH}/me").status_code == 401
    admin_client.cookies.set("access_token", access_token)
    assert admin_client.get(f"{AUTH}/me").status_code == 401
    admin_client.cookies.set("refresh_token", refresh_token)
    assert admin_client.post(f"{AUTH}/refresh").status_code == 401


def test_logout_without_a_session_still_answers_204(client: TestClient, new_client: Callable[..., TestClient]) -> None:
    unknown = new_client()
    unknown.cookies.set("refresh_token", "not-a-known-token")

    for response in (client.post(f"{AUTH}/logout"), unknown.post(f"{AUTH}/logout")):
        assert response.status_code == 204
        _assert_cleared(set_cookies(response))  # type: ignore[arg-type]  # Morsel mapping


def test_a_session_of_one_user_never_identifies_another(
    admin_client: TestClient, staff_client: TestClient, admin: User, staff: User
) -> None:
    assert admin_client.get(f"{AUTH}/me").json()["id"] == str(admin.id)
    assert staff_client.get(f"{AUTH}/me").json()["id"] == str(staff.id)
    assert UUID(staff_client.get(f"{AUTH}/me").json()["id"]).version == 4


def test_auth_routes_document_their_error_answers_and_the_cookie_scheme(app: FastAPI) -> None:
    document = app.openapi()
    paths = document["paths"]

    assert {"401", "429"} <= set(paths[f"{AUTH}/login"]["post"]["responses"])
    assert "401" in paths[f"{AUTH}/refresh"]["post"]["responses"]
    assert "204" in paths[f"{AUTH}/logout"]["post"]["responses"]
    assert "401" in paths[f"{AUTH}/me"]["get"]["responses"]
    assert document["components"]["schemas"]["LoginIn"]["additionalProperties"] is False
    [scheme] = document["components"]["securitySchemes"].values()
    assert (scheme["type"], scheme["in"], scheme["name"]) == ("apiKey", "cookie", "access_token")
    assert BASE_URL.startswith("https://")
