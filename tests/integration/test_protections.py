"""What every route shares: request limit, body limit, security headers and no docs in production."""

from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.main import create_app
from app.shared.infrastructure.config import Settings
from app.shared.infrastructure.http.middleware import MAX_BODY_BYTES, WINDOW_SECONDS, RequestLimit

LOGOUT = "/api/v1/auth/logout"
ORDERS = "/api/v1/orders"


def _client(app: FastAPI, ip: str = "203.0.113.5") -> TestClient:
    return TestClient(app, raise_server_exceptions=False, client=(ip, 50000))


def test_an_address_over_the_limit_waits_and_the_others_go_on(settings: Settings) -> None:
    app = create_app(settings.model_copy(update={"requests_per_minute": 3}))
    limited = _client(app)

    answers = [limited.get("/nowhere") for _ in range(4)]

    assert [answer.status_code for answer in answers] == [404, 404, 404, 429]
    refused = answers[-1]
    assert refused.headers["content-type"] == "application/problem+json"
    assert refused.json()["detail"] == "Too many attempts; try again later"
    assert 1 <= int(refused.headers["retry-after"]) <= WINDOW_SECONDS
    assert refused.headers["x-content-type-options"] == "nosniff"
    assert _client(app, "203.0.113.6").get("/nowhere").status_code == 404


def test_the_limit_starts_again_with_the_next_minute() -> None:
    moments = iter([0.0, 1.0, WINDOW_SECONDS + 1.0])
    app = FastAPI()
    client = _client(RequestLimit(app, max_requests=1, clock=lambda: next(moments)))  # type: ignore[arg-type]

    assert [client.get("/nowhere").status_code for _ in range(3)] == [404, 429, 404]


def test_a_body_over_the_limit_is_refused_when_its_size_is_announced(settings: Settings) -> None:
    response = _client(create_app(settings)).post(ORDERS, content=b"x" * (MAX_BODY_BYTES + 1))

    assert response.status_code == 413
    assert response.json()["detail"] == "The request is too large"


def test_a_body_over_the_limit_is_refused_when_it_arrives_in_pieces(settings: Settings) -> None:
    def pieces() -> Iterator[bytes]:
        for _ in range(3):
            yield b"x" * (MAX_BODY_BYTES // 2)

    response = _client(create_app(settings)).post(
        ORDERS, content=pieces(), headers={"content-type": "application/json"}
    )

    assert response.status_code == 413
    assert response.headers["content-type"] == "application/problem+json"


def test_every_answer_carries_the_security_headers(settings: Settings) -> None:
    response = _client(create_app(settings)).get("/api/v1/auth/me")

    assert response.status_code == 401
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert response.headers["cache-control"] == "no-store"


def test_an_unexpected_error_carries_the_security_headers_too(settings: Settings) -> None:
    app = create_app(settings)

    def broken() -> None:
        raise RuntimeError("unexpected")

    app.add_api_route("/broken", broken)
    response = _client(app).get("/broken")

    assert response.status_code == 500
    assert response.json()["detail"] == "Unexpected error"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["cache-control"] == "no-store"


@pytest.mark.parametrize(("environment", "status"), [("production", 404), ("development", 200)])
def test_the_docs_are_not_served_in_production(settings: Settings, environment: str, status: int) -> None:
    changes = {"environment": environment, "jwt_secret": SecretStr("s" * 32)}
    client = _client(create_app(settings.model_copy(update=changes)))

    assert [client.get(path).status_code for path in ("/docs", "/redoc", "/openapi.json")] == [status] * 3
