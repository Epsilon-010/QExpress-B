"""Application settings, read from environment variables and `.env`."""

import re
from functools import lru_cache
from typing import Literal, Self

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# The value shipped in `.env.example`: good enough to try the system locally, never for real sessions.
PLACEHOLDER_JWT_SECRET = "replace-me-with-secrets-token-urlsafe-48"  # noqa: S105 - public placeholder


_WEB_ADDRESS = re.compile(r"https?://[^/\s?#]+(/[^\s?#]*)?")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Production unless told otherwise: a forgotten variable must not turn its checks off.
    environment: Literal["development", "test", "production"] = "production"
    database_url: str
    cors_origins: list[str] = []

    # Where customers open the app from their own phone: the links shared with them start with it.
    public_app_url: str = "http://127.0.0.1:5183"

    # Where the API listens, and which reverse proxies may tell it the real client address.
    # Empty means X-Forwarded-For is ignored: otherwise any client could fake its address
    # and dodge the per-client login limit.
    api_host: str = "127.0.0.1"
    api_port: int = 8030
    trusted_proxy_ips: list[str] = []

    # Sessions. The secret signs the access tokens: whoever knows it can impersonate any user.
    jwt_secret: SecretStr = Field(min_length=32)
    cookie_secure: bool = True
    access_token_minutes: int = Field(default=15, gt=0)
    login_max_failures_per_client: int = Field(default=5, gt=0)
    # Across every email, so one address cannot try a common password on many accounts.
    login_max_failures_per_address: int = Field(default=30, gt=0)
    login_max_failures_per_account: int = Field(default=50, gt=0)
    login_window_minutes: int = Field(default=15, gt=0)

    # Every route, per client address. The whole office may share one, so it leaves plenty of room.
    requests_per_minute: int = Field(default=600, gt=0)

    @field_validator("cors_origins")
    @classmethod
    def _origins_are_explicit(cls, origins: list[str]) -> list[str]:
        # Sessions travel in cookies, so a wildcard would let any site call the API as the user.
        if any("*" in origin for origin in origins):
            raise ValueError("CORS origins must be explicit; wildcards are not allowed")
        return origins

    @field_validator("public_app_url")
    @classmethod
    def _public_address_is_a_web_one(cls, address: str) -> str:
        if not _WEB_ADDRESS.fullmatch(address):
            raise ValueError("PUBLIC_APP_URL must be a web address, like https://example.com")
        return address.rstrip("/")

    @model_validator(mode="after")
    def _production_has_its_own_secret(self) -> Self:
        if self.environment == "production" and self.jwt_secret.get_secret_value() == PLACEHOLDER_JWT_SECRET:
            raise ValueError("JWT_SECRET must be replaced with a random value in production")
        return self

    @model_validator(mode="after")
    def _production_cookies_need_https(self) -> Self:
        if self.environment == "production" and not self.cookie_secure:
            raise ValueError("COOKIE_SECURE must be true in production")
        return self

    @model_validator(mode="after")
    def _production_links_are_private(self) -> Self:
        # The link is the only key to the order, so it must not travel in the clear.
        if self.environment == "production" and not self.public_app_url.startswith("https://"):
            raise ValueError("PUBLIC_APP_URL must use https in production")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
