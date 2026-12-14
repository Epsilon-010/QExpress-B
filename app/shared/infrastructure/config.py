"""Application settings, read from environment variables and `.env`."""

from functools import lru_cache
from typing import Literal

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    environment: Literal["development", "test", "production"] = "development"
    database_url: str
    cors_origins: list[str] = []

    @field_validator("cors_origins")
    @classmethod
    def _origins_are_explicit(cls, origins: list[str]) -> list[str]:
        # Sessions travel in cookies, so a wildcard would let any site call the API as the user.
        if any("*" in origin for origin in origins):
            raise ValueError("CORS origins must be explicit; wildcards are not allowed")
        return origins


@lru_cache
def get_settings() -> Settings:
    return Settings()
