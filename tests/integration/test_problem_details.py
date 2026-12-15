"""Every 4xx/5xx answer follows RFC 9457 (application/problem+json)."""

import pytest
from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel, ConfigDict

from app.shared.infrastructure.config import Settings
from app.shared.infrastructure.http.problems import install_problem_handlers, problem


class Payload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    quantity: int


def _app() -> FastAPI:
    app = FastAPI()
    install_problem_handlers(app)
    router = APIRouter()

    @router.get("/conflict")
    def conflict() -> None:
        raise problem(409, "That folio already exists")

    @router.get("/crash")
    def crash() -> None:
        raise RuntimeError("secret internal detail")

    @router.post("/payload")
    def payload(body: Payload) -> Payload:
        return body

    app.include_router(router)
    return app


def _client() -> TestClient:
    return TestClient(_app(), raise_server_exceptions=False)


def test_a_raised_problem_keeps_its_status_and_detail() -> None:
    response = _client().get("/conflict")

    assert response.status_code == 409
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json() == {
        "type": "about:blank",
        "title": "Conflict",
        "status": 409,
        "detail": "That folio already exists",
    }


def test_a_status_code_without_a_standard_phrase_still_answers_a_problem() -> None:
    app = _app()

    @app.get("/custom")
    def custom() -> None:
        raise problem(499, "Client closed the request")

    response = TestClient(app, raise_server_exceptions=False).get("/custom")

    assert response.status_code == 499
    assert response.json() == {
        "type": "about:blank",
        "title": "Error",
        "status": 499,
        "detail": "Client closed the request",
    }


def test_a_wildcard_cors_origin_is_rejected_because_cookies_carry_the_session() -> None:
    with pytest.raises(ValueError, match="CORS origins must be explicit"):
        Settings(
            _env_file=None,
            database_url="postgresql+psycopg://u:p@127.0.0.1/db",
            jwt_secret="s" * 32,
            cors_origins=["*"],
        )


def test_an_unknown_route_is_a_404_problem(client: TestClient) -> None:
    response = client.get("/api/v1/does-not-exist")

    assert response.status_code == 404
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json() == {"type": "about:blank", "title": "Not Found", "status": 404, "detail": "Not Found"}


def test_a_validation_error_names_the_fields_and_never_echoes_the_input() -> None:
    response = _client().post("/payload", json={"name": "bolt", "quantity": "many-secret", "extra": 1})

    body = response.json()
    assert response.status_code == 422
    assert response.headers["content-type"] == "application/problem+json"
    assert body["title"] == "Unprocessable Entity"
    assert body["detail"] == "Invalid fields: extra, quantity"
    assert {tuple(error["loc"]) for error in body["errors"]} == {("body", "quantity"), ("body", "extra")}
    assert all(set(error) == {"loc", "msg", "type"} for error in body["errors"])
    assert "many-secret" not in response.text


def test_an_unhandled_error_is_a_500_problem_without_internal_details() -> None:
    response = _client().get("/crash")

    assert response.status_code == 500
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json() == {
        "type": "about:blank",
        "title": "Internal Server Error",
        "status": 500,
        "detail": "Unexpected error",
    }
    assert "secret" not in response.text


def test_environment_defaults_to_production_when_nothing_sets_it(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ENVIRONMENT", raising=False)

    settings = Settings(
        _env_file=None,
        database_url="postgresql+psycopg://u:p@127.0.0.1/db",
        jwt_secret="s" * 32,
        public_app_url="https://example.com",
        cookie_secure=True,
    )

    assert settings.environment == "production"
