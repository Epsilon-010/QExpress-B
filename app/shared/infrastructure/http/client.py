from ipaddress import IPv6Address, ip_address, ip_network

from fastapi import Request

# An IPv6 customer owns a whole /64, so counting single addresses would let it start over at will.
_IPV6_PREFIX = 64
# Longer than any address: what does not fit never reaches the database.
_MAX_UNPARSED_LENGTH = 64


def normalize_address(host: str) -> str:
    """One text per client: an IPv4 address, the /64 network of an IPv6 one, or the bounded raw text."""
    try:
        address = ip_address(host)
    except ValueError:
        return host[:_MAX_UNPARSED_LENGTH]
    if not isinstance(address, IPv6Address):
        return str(address)
    if address.ipv4_mapped is not None:
        return str(address.ipv4_mapped)
    return str(ip_network((int(address), _IPV6_PREFIX), strict=False))


def client_ip(request: Request) -> str:
    """The address the limits count by. `app.serve` decides which proxies may speak for a client."""
    return normalize_address(request.client.host) if request.client else "unknown"
