"""Application settings, read from environment variables and `.env`."""

from functools import lru_cache
from typing import Literal, Self

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# The value shipped in `.env.example`: good enough to try the system locally, never for real sessions.
PLACEHOLDER_JWT_SECRET = "replace-me-with-secrets-token-urlsafe-48"  # noqa: S105 - public placeholder


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    environment: Literal["development", "test", "production"] = "development"
    database_url: str
    cors_origins: list[str] = []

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
    login_max_failures_per_account: int = Field(default=50, gt=0)
    login_window_minutes: int = Field(default=15, gt=0)

    @field_validator("cors_origins")
    @classmethod
    def _origins_are_explicit(cls, origins: list[str]) -> list[str]:
        # Sessions travel in cookies, so a wildcard would let any site call the API as the user.
        if any("*" in origin for origin in origins):
            raise ValueError("CORS origins must be explicit; wildcards are not allowed")
        return origins

    @model_validator(mode="after")
    def _production_has_its_own_secret(self) -> Self:
        if self.environment == "production" and self.jwt_secret.get_secret_value() == PLACEHOLDER_JWT_SECRET:
            raise ValueError("JWT_SECRET must be replaced with a random value in production")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
