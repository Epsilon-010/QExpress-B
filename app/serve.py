"""Run the API: `uv run python -m app.serve [--reload]`.

Use this instead of calling uvicorn by hand: uvicorn trusts `X-Forwarded-For` from 127.0.0.1 by
default, which lets a client behind a local proxy invent its address.
"""

import argparse
from typing import Any

import uvicorn

from app.shared.infrastructure.config import Settings, get_settings


def uvicorn_options(settings: Settings, *, reload: bool) -> dict[str, Any]:
    options: dict[str, Any] = {
        "factory": True,
        "host": settings.api_host,
        "port": settings.api_port,
        "reload": reload,
        "proxy_headers": bool(settings.trusted_proxy_ips),
    }
    if settings.trusted_proxy_ips:
        options["forwarded_allow_ips"] = settings.trusted_proxy_ips
    return options


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the QExpress API")
    parser.add_argument("--reload", action="store_true", help="restart on code changes (development)")
    arguments = parser.parse_args()
    uvicorn.run("app.main:app", **uvicorn_options(get_settings(), reload=arguments.reload))


if __name__ == "__main__":
    main()
