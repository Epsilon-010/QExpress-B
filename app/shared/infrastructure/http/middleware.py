"""Protections every answer and every request go through, whatever the route."""

import math
import time
from collections import Counter
from collections.abc import Callable

from fastapi import HTTPException
from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.shared.infrastructure.http.client import normalize_address
from app.shared.infrastructure.http.problems import problem_response

# Far above the largest real request (a whole inventory with its notes).
MAX_BODY_BYTES = 1024 * 1024
WINDOW_SECONDS = 60

_TOO_LARGE = "The request is too large"
_TOO_MANY = "Too many attempts; try again later"
_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    # Answers carry personal data: neither the browser nor a proxy keeps them.
    "Cache-Control": "no-store",
}


class SecurityHeaders:
    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in _HEADERS.items():
                    headers.setdefault(name, value)
            await send(message)

        await self._app(scope, receive, send_with_headers if scope["type"] == "http" else send)


class BodyLimit:
    """Refuses a body over the limit, whether its size is announced or only found out while reading it."""

    def __init__(self, app: ASGIApp, max_bytes: int = MAX_BODY_BYTES) -> None:
        self._app = app
        self._max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        announced = Headers(scope=scope).get("content-length", "")
        if announced.isdecimal() and int(announced) > self._max_bytes:
            await problem_response(413, _TOO_LARGE)(scope, receive, send)
            return
        read = 0

        async def receive_bounded() -> Message:
            nonlocal read
            message = await receive()
            read += len(message.get("body", b""))
            if read > self._max_bytes:
                raise HTTPException(413, _TOO_LARGE)
            return message

        await self._app(scope, receive_bounded, send)


class RequestLimit:
    """At most `max_requests` per minute from one address, refused before any work is done for them.

    The count lives in the memory of the process: the API runs as one. The login and the customer
    link keep their own stricter limits in the database.
    """

    def __init__(self, app: ASGIApp, max_requests: int, clock: Callable[[], float] = time.monotonic) -> None:
        self._app = app
        self._max_requests = max_requests
        self._clock = clock
        self._counts: Counter[str] = Counter()
        self._window_ends = 0.0

    def _seconds_to_wait(self, address: str) -> int:
        """Count one request; zero when it may go on."""
        now = self._clock()
        if now >= self._window_ends:
            self._counts.clear()
            self._window_ends = now + WINDOW_SECONDS
        self._counts[address] += 1
        return 0 if self._counts[address] <= self._max_requests else math.ceil(self._window_ends - now)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            client = scope.get("client")
            wait = self._seconds_to_wait(normalize_address(client[0]) if client else "unknown")
            if wait:
                response = problem_response(429, _TOO_MANY)
                response.headers["Retry-After"] = str(wait)
                await response(scope, receive, send)
                return
        await self._app(scope, receive, send)
