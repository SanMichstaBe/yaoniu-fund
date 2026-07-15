"""Pure runtime network-security helpers."""

import ipaddress
from urllib.parse import urlsplit

LOOPBACK_ADDRESS = "127.0.0.1"


def is_loopback_address(address):
    """Return whether an address identifies the local loopback interface."""
    host = _extract_host(address)
    if not host:
        return False
    if host.rstrip(".").lower() == "localhost":
        return True
    try:
        parsed = ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        return False
    if parsed.is_loopback:
        return True
    mapped = getattr(parsed, "ipv4_mapped", None)
    return bool(mapped and mapped.is_loopback)


def _extract_host(address):
    if not isinstance(address, str):
        return ""
    value = address.strip()
    if not value:
        return ""

    if "://" in value or value.startswith("//"):
        parsed = urlsplit(value if "://" in value else "http:" + value)
        try:
            return parsed.hostname or ""
        except ValueError:
            return ""

    if value.startswith("["):
        closing = value.find("]")
        if closing < 0:
            return ""
        suffix = value[closing + 1:]
        if suffix and (not suffix.startswith(":") or not suffix[1:].isdigit()):
            return ""
        return value[1:closing]

    if value.count(":") == 1:
        host, port = value.rsplit(":", 1)
        if port.isdigit():
            return host
    return value
