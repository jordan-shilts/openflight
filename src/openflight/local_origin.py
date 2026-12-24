"""Which requests may run a command that changes the machine (power off).

The server answers anyone on the network and sends permissive CORS headers,
so any web page open on any device in the house could otherwise POST
``/api/shutdown`` (a plain form POST needs no CORS preflight) and turn the
monitor off. A request is local when:

- its ``Host`` names this machine: loopback (all of 127.0.0.0/8), one of its
  LAN addresses, or its host name (``<name>.local``). A ``*.local`` Host that
  is not the host name (avahi's ``<name>-2.local`` after a name clash) counts
  only when the Origin is that same name. A page that rebinds its own DNS name to the
  Pi's address still sends its own name as Host, so DNS rebinding fails; and
- its ``Origin``, when the browser sends one, is that same host (the kiosk at
  ``http://localhost:8080``, the phone page), or loopback calling loopback
  (the Vite dev server at ``127.0.0.1:5173`` proxies with its own Origin).

The phone app is the same UI opened at ``http://<pi address>:<port>``, so its
requests are same-origin and pass. A client with no browser (curl from the
LAN) sends no Origin and still passes the Host check: this guards against
web pages, not against someone on the network on purpose. A shared token is
the next step for that.
"""

from __future__ import annotations

import ipaddress
import socket
from typing import Callable, Iterable
from urllib.parse import urlsplit

LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def _hostname(netloc: str) -> str:
    """Host part of a ``Host`` header or an origin's netloc, lower case, no port."""
    netloc = netloc.strip().lower()
    if netloc.startswith("["):
        return netloc[1:].split("]", 1)[0]
    if netloc.count(":") > 1:  # bare IPv6
        return netloc
    return netloc.rsplit(":", 1)[0] if ":" in netloc else netloc


def own_hosts(lan: Callable[[], Iterable[str]] | None = None) -> set[str]:
    """Names and addresses that mean this machine."""
    from openflight.phone_link import lan_addresses, mdns_hostname  # pylint: disable=import-outside-toplevel

    hosts = set(LOOPBACK_HOSTS)
    try:
        hosts.update(a.lower() for a in (lan() if lan is not None else lan_addresses(None)))
    except OSError:
        pass
    mdns = mdns_hostname()
    if mdns:
        hosts.add(mdns)
    try:
        name = socket.gethostname().lower()
        hosts.update({name, name.split(".")[0], f"{name.split('.')[0]}.local"})
    except OSError:
        pass
    return hosts


def is_local_request(
    origin: str | None, host_header: str | None, hosts: set[str] | None = None
) -> bool:
    """Whether a request comes from this machine's own UI (kiosk, phone page, dev server)."""
    if not host_header:
        return False
    hosts = own_hosts() if hosts is None else hosts
    host = _hostname(host_header)
    own = host in hosts or _loopback(host)
    # avahi renames the Pi "<name>-2.local" when its name is taken on the LAN,
    # while gethostname() still says "<name>": a .local name resolves only by
    # mDNS on this network, so it is accepted when the page itself is on it
    mdns = host.endswith(".local") and len(host) > len(".local")
    if not own and not mdns:
        return False
    if origin is None or origin == "":
        return own
    if origin == "null":
        return False
    parts = urlsplit(origin)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return False
    origin_host = _hostname(parts.netloc)
    if origin_host == host:
        return True
    if not own:
        return False
    # a loopback page (the Vite dev server's proxy) may call a loopback Host;
    # a page on some other computer's localhost may not call the Pi's address
    return _loopback(origin_host) and _loopback(host)


def _loopback(host: str) -> bool:
    """localhost, *.localhost, ::1 and all of 127.0.0.0/8 (Debian maps the host name to 127.0.1.1)."""
    if host in LOOPBACK_HOSTS or host.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False
