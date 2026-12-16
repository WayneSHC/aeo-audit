"""Refuse requests to addresses that are not on the public internet. Standard library only.

A tool that fetches whatever URL it is handed can be pointed at the network it
runs in: a cloud metadata endpoint, a database admin page, a router. Checking the
URL when it is typed is not enough, because a public-looking name can resolve to
a private address and a public page can redirect to one. `Guard.check` is
therefore called immediately before every request, redirect hops included (see
`runner.py`, which hooks it into the HTTP client).

`check` alone does not pin the connection to the address it checked: between this
lookup and the HTTP client's own lookup a hostile DNS server could answer
differently (DNS rebinding). `Guard.addresses` returns the checked addresses so a
caller that opens the socket itself can connect to exactly those; `egress_proxy`
does, and the headless browser goes through it. The plain HTTP client does not,
which is listed under known limitations.
"""

from __future__ import annotations

import socket
import time
from typing import Callable, Iterable

from actor_input import as_ip, is_public_host, wire_host


class BlockedAddress(Exception):
    """The host is not, or could not be confirmed to be, on the public internet."""


def resolve(host: str) -> list[str]:
    infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    return list(dict.fromkeys(info[4][0] for info in infos))


def _is_public_address(text: str) -> bool:
    ip = as_ip(text.split("%", 1)[0])       # drop an IPv6 zone id
    return ip is not None and ip.is_global and not ip.is_multicast


class Guard:
    """Decides, host by host, whether a request may be made.

    `allow_hosts` names hosts that are exempt, matched exactly. It exists for
    development against a local server; an allowlist of named hosts is used rather
    than an on/off switch so that turning it on for one host cannot open the rest
    of the private network.
    """

    def __init__(self, allow_hosts: Iterable[str] = (),
                 resolver: Callable[[str], list[str]] = resolve, ttl: float = 30.0) -> None:
        self.allow_hosts = frozenset(h.strip().lower() for h in allow_hosts if h.strip())
        self._resolver = resolver
        self._ttl = ttl
        self._cache: dict[str, tuple[float, list[str]]] = {}

    def _lookup(self, host: str) -> list[str]:
        now = time.monotonic()
        hit = self._cache.get(host)
        if hit is not None and now < hit[0]:
            return hit[1]
        try:
            addresses = list(self._resolver(host))
        except (OSError, UnicodeError):
            addresses = []
        self._cache[host] = (now + self._ttl, addresses)
        return addresses

    def addresses(self, host: str) -> list[str]:
        """The addresses a connection to `host` may be made to.

        Raises BlockedAddress if the host is not public. Connecting to one of the
        returned addresses, rather than to the name, is what makes the check and
        the connection agree.
        """
        raw = (host or "").strip().lower()
        if raw.startswith("[") and raw.endswith("]"):
            raw = raw[1:-1]
        try:
            name = wire_host(raw)
        except ValueError:
            name = None
        if raw in self.allow_hosts or (name is not None and name in self.allow_hosts):
            target = name or raw
            if as_ip(target) is not None:
                return [target]
            return self._lookup(target) or [target]
        if name is None:
            raise BlockedAddress(f"{host!r} is not a valid hostname.")
        if not is_public_host(name):
            raise BlockedAddress(f"{name} is a non-public address.")
        if as_ip(name) is not None:
            return [name]
        addresses = self._lookup(name)
        if not addresses:
            raise BlockedAddress(
                f"{name} could not be resolved, so it cannot be confirmed as public.")
        private = [a for a in addresses if not _is_public_address(a)]
        if private:
            raise BlockedAddress(f"{name} resolves to a non-public address ({private[0]}).")
        return addresses

    def check(self, host: str) -> None:
        """Return quietly if `host` may be requested; raise BlockedAddress otherwise."""
        self.addresses(host)
