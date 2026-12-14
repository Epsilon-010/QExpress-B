from app.serve import uvicorn_options
from app.shared.infrastructure.config import Settings

SECRET = "unit-test-secret-with-at-least-32-chars"


def _settings(**overrides: object) -> Settings:
    base = Settings(_env_file=None, database_url="postgresql+psycopg://u:p@127.0.0.1/db", jwt_secret=SECRET)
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
