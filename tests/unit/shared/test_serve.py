import logging
from logging.config import dictConfig

import pytest

from app.serve import uvicorn_options
from app.shared.infrastructure.config import Settings

SECRET = "unit-test-secret-with-at-least-32-chars"


def _settings(**overrides: object) -> Settings:
    base = Settings(
        _env_file=None, environment="test", database_url="postgresql+psycopg://u:p@127.0.0.1/db", jwt_secret=SECRET
    )
    return base.model_copy(update=overrides)


def test_forwarded_headers_are_ignored_unless_a_proxy_is_trusted() -> None:
    options = uvicorn_options(_settings(), reload=False)

    assert options["proxy_headers"] is False
    assert options["host"] == "127.0.0.1"
    assert options["port"] == 8030
    assert options["factory"] is True
    assert options["reload"] is False


def test_forwarded_headers_are_read_only_from_the_trusted_proxies() -> None:
    options = uvicorn_options(_settings(trusted_proxy_ips=["10.0.0.5"], api_port=9000), reload=True)

    assert options["proxy_headers"] is True
    assert options["forwarded_allow_ips"] == ["10.0.0.5"]
    assert options["port"] == 9000
    assert options["reload"] is True


def test_the_access_log_never_shows_the_token_of_a_customer_link(capsys: pytest.CaptureFixture[str]) -> None:
    dictConfig(uvicorn_options(_settings(), reload=False)["log_config"])
    line = '%s - "%s %s HTTP/%s" %d'

    logging.getLogger("uvicorn.access").info(line, "10.0.0.1:1", "GET", "/api/v1/tracking/secret-token?a=1", "1.1", 200)
    logging.getLogger("uvicorn.access").info(line, "10.0.0.1:1", "GET", "/api/v1/%74racking%2Fsecret-token", "1.1", 200)
    logging.getLogger("uvicorn.access").info(line, "10.0.0.1:1", "GET", "/api/v1/tracking/x%0AINFO: forged", "1.1", 200)
    logging.getLogger("uvicorn.access").info(line, "10.0.0.1:1", "GET", "/api/v1/orders/123", "1.1", 200)

    logged = capsys.readouterr().out
    assert "secret-token" not in logged
    # One line per request: an encoded line break never becomes a real one.
    assert len(logged.splitlines()) == 4
    assert "/api/v1/tracking/***?a=1" in logged
    assert "/api/v1/orders/123" in logged
