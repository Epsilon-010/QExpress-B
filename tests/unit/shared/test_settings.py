import pytest
from pydantic import ValidationError

from app.shared.infrastructure.config import PLACEHOLDER_JWT_SECRET, Settings

DATABASE_URL = "postgresql+psycopg://u:p@127.0.0.1/db"
SECRET = "s" * 32


def _settings(**values: object) -> Settings:
    given: dict[str, object] = {"environment": "development", **values}
    return Settings(_env_file=None, database_url=DATABASE_URL, **given)  # type: ignore[arg-type]  # test helper


def test_auth_settings_have_safe_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ["COOKIE_SECURE", "ACCESS_TOKEN_MINUTES", "LOGIN_MAX_FAILURES_PER_CLIENT"]:
        monkeypatch.delenv(name, raising=False)
    for name in [
        "LOGIN_MAX_FAILURES_PER_ACCOUNT",
        "LOGIN_WINDOW_MINUTES",
        "LOGIN_MAX_FAILURES_PER_ADDRESS",
        "REQUESTS_PER_MINUTE",
    ]:
        monkeypatch.delenv(name, raising=False)

    settings = _settings(jwt_secret=SECRET)

    assert settings.jwt_secret.get_secret_value() == SECRET
    assert SECRET not in repr(settings)
    assert settings.cookie_secure is True
    assert settings.access_token_minutes == 15
    assert settings.login_max_failures_per_client == 5
    assert settings.login_max_failures_per_account == 50
    assert settings.login_window_minutes == 15
    assert settings.login_max_failures_per_address == 30
    assert settings.requests_per_minute == 600


def test_the_jwt_secret_is_required(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("JWT_SECRET", raising=False)

    with pytest.raises(ValidationError, match="jwt_secret"):
        _settings()


def test_a_jwt_secret_shorter_than_32_characters_is_rejected() -> None:
    with pytest.raises(ValidationError, match=r"jwt_secret\n.*at least 32"):
        _settings(jwt_secret="s" * 31)


def test_the_example_jwt_secret_is_rejected_in_production() -> None:
    assert _settings(jwt_secret=PLACEHOLDER_JWT_SECRET, environment="development").environment == "development"
    with pytest.raises(ValidationError, match="JWT_SECRET must be replaced"):
        _settings(jwt_secret=PLACEHOLDER_JWT_SECRET, environment="production")


def test_the_public_address_is_kept_without_its_final_slash() -> None:
    settings = _settings(jwt_secret=SECRET, public_app_url="https://example.com/")

    assert settings.public_app_url == "https://example.com"


@pytest.mark.parametrize("address", ["example.com", "ftp://example.com", "", "https://", "https://example.com/?a=1"])
def test_a_public_address_that_is_not_a_web_one_is_rejected(address: str) -> None:
    with pytest.raises(ValidationError, match="PUBLIC_APP_URL"):
        _settings(jwt_secret=SECRET, public_app_url=address)


def test_the_customer_link_needs_https_in_production() -> None:
    with pytest.raises(ValidationError, match="PUBLIC_APP_URL must use https"):
        _settings(jwt_secret=SECRET, environment="production", public_app_url="http://example.com")

    assert _settings(jwt_secret=SECRET, environment="production", public_app_url="https://example.com")


def test_production_refuses_session_cookies_without_https() -> None:
    with pytest.raises(ValidationError, match="COOKIE_SECURE must be true"):
        _settings(
            jwt_secret=SECRET, environment="production", public_app_url="https://example.com", cookie_secure=False
        )
