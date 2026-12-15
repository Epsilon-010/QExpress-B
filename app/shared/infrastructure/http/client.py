from fastapi import Request


def client_ip(request: Request) -> str:
    """The address the limits count by. `app.serve` decides which proxies may speak for a client."""
    return request.client.host if request.client else "unknown"
