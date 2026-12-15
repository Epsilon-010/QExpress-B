"""Run the API: `uv run python -m app.serve [--reload]`.

Use this instead of calling uvicorn by hand: uvicorn trusts `X-Forwarded-For` from 127.0.0.1 by
default, which lets a client behind a local proxy invent its address.
"""

import argparse
import logging
import re
from copy import deepcopy
from typing import Any

import uvicorn
from uvicorn.config import LOGGING_CONFIG

from app.shared.infrastructure.config import Settings, get_settings

_PRIVATE_LINK = re.compile(r"(/tracking/)[^/?\s]+")


class PrivateLinkFilter(logging.Filter):
    """Takes the token of a customer link out of the access log: whoever reads it could open the order."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(
                _PRIVATE_LINK.sub(r"\1***", value) if isinstance(value, str) else value for value in record.args
            )
        return True


def _log_config() -> dict[str, Any]:
    config = deepcopy(LOGGING_CONFIG)
    config["filters"] = {"private_links": {"()": "app.serve.PrivateLinkFilter"}}
    config["handlers"]["access"]["filters"] = ["private_links"]
    return config


def uvicorn_options(settings: Settings, *, reload: bool) -> dict[str, Any]:
    options: dict[str, Any] = {
        "factory": True,
        "host": settings.api_host,
        "port": settings.api_port,
        "reload": reload,
        "log_config": _log_config(),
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
