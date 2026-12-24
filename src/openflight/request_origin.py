"""Whether a request comes from this device itself or from somewhere on a network."""

from flask import Request

LOCAL_ADDRESSES = frozenset({"127.0.0.1", "::1"})
# A proxy on this device (`tailscale serve`, nginx) connects from loopback too,
# but says who it speaks for.
_FORWARDED_HEADERS = ("X-Forwarded-For", "Forwarded")


def is_from_this_device(request: Request) -> bool:
    """True only for a program on this device, never for one behind a local proxy."""
    if request.remote_addr not in LOCAL_ADDRESSES:
        return False
    return not any(header in request.headers for header in _FORWARDED_HEADERS)
