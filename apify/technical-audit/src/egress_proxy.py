"""A forward proxy on the loopback interface that only connects to public addresses.

The headless browser runs whatever JavaScript the audited page ships. That script
can make the browser request addresses inside the network this tool runs in:
directly, through a redirect, an iframe, a WebSocket, a popup or a service
worker, or by serving a hostname whose DNS answer changes between the check and
the connection (DNS rebinding), which also lets the script read the reply.
Intercepting requests inside the browser covers some of those paths and not
others. Sending all of the browser's traffic through this proxy covers them at
the one point they share: the outgoing connection.

For each connection the proxy asks `netguard.Guard` for the addresses the host
may be reached at, and connects to one of those addresses itself. The name is
never resolved a second time, so there is no gap for a changed DNS answer.

Standard library only. It handles what a browser sends to an HTTP proxy: CONNECT
(HTTPS and WebSockets) and absolute-URI requests (plain HTTP).
"""

from __future__ import annotations

import secrets
import select
import socket
import socketserver
import threading
from urllib.parse import urlsplit

from netguard import BlockedAddress

MAX_HEAD_BYTES = 64 * 1024
CONNECT_TIMEOUT = 10.0
# Longer than the longest read timeout a client may be given (60 s), so that a
# slow site is reported by the client's own timeout and not as a dropped connection.
IDLE_TIMEOUT = 75.0
# Carried by the replies this proxy writes itself (a refusal, a failed connection),
# with the proxy's token as its value. A plain-HTTP client gets those replies in
# the place of the site's answer and has no other way to tell the two apart.
REPLY_HEADER = "X-Aeo-Egress"
# Headers that describe the hop to the proxy, not the request to the site.
HOP_HEADERS = frozenset({b"connection", b"proxy-connection", b"proxy-authorization",
                         b"keep-alive"})


def _reply(sock: socket.socket, token: str, status: int, reason: str, body: str = "") -> None:
    payload = body.encode("ascii", "replace")
    head = (f"HTTP/1.1 {status} {reason}\r\nContent-Type: text/plain\r\n"
            f"{REPLY_HEADER}: {token}\r\n"
            f"Content-Length: {len(payload)}\r\nConnection: close\r\n\r\n")
    try:
        sock.sendall(head.encode("ascii") + payload)
    except OSError:
        pass


def _plan(method: bytes, target: bytes, version: bytes, headers: list[bytes],
          rest: bytes) -> tuple[str, int, bytes]:
    """Where to connect, and what to send there first. ValueError if not a proxy request."""
    if method == b"CONNECT":
        parts = urlsplit("//" + target.decode("ascii"))
        if not parts.hostname or parts.port is None:
            raise ValueError("CONNECT needs host:port")
        return parts.hostname, parts.port, rest
    parts = urlsplit(target.decode("latin-1"))
    if parts.scheme != "http" or not parts.hostname:
        raise ValueError("expected an absolute http:// URI")
    path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
    kept = [line for line in headers
            if line.split(b":", 1)[0].strip().lower() not in HOP_HEADERS]
    # One request per upstream connection. A reused connection would carry a
    # second request, possibly for another host, to an address vetted for the first.
    head = b"\r\n".join([b" ".join([method, path.encode("latin-1"), version]),
                         *kept, b"Connection: close"]) + b"\r\n\r\n"
    return parts.hostname, parts.port or 80, head + rest


def _relay(client: socket.socket, upstream: socket.socket) -> None:
    while True:
        readable, _, _ = select.select([client, upstream], [], [], IDLE_TIMEOUT)
        if not readable:
            return
        for source in readable:
            data = source.recv(65536)
            if not data:
                return
            (upstream if source is client else client).sendall(data)


class _Handler(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        client: socket.socket = self.request
        client.settimeout(IDLE_TIMEOUT)
        owner: EgressProxy = self.server.owner          # type: ignore[attr-defined]
        token = owner.token
        head = b""
        try:
            while b"\r\n\r\n" not in head:
                if len(head) > MAX_HEAD_BYTES:
                    return _reply(client, token, 431, "Request Header Fields Too Large")
                chunk = client.recv(65536)
                if not chunk:
                    return None
                head += chunk
        except OSError:
            return None

        block, _, rest = head.partition(b"\r\n\r\n")
        lines = block.split(b"\r\n")
        try:
            method, target, version = lines[0].split(b" ", 2)
            host, port, first_bytes = _plan(method, target, version, lines[1:], rest)
        except (ValueError, UnicodeError):
            return _reply(client, token, 400, "Bad Request",
                          "This proxy accepts CONNECT and absolute http:// requests only.")

        try:
            addresses = owner.guard.addresses(host)
        except BlockedAddress as exc:
            owner.note_blocked(host)
            return _reply(client, token, 403, "Forbidden", str(exc))

        upstream = None
        for address in addresses:
            try:
                upstream = socket.create_connection((address, port), timeout=CONNECT_TIMEOUT)
                break
            except OSError:
                continue
        if upstream is None:
            return _reply(client, token, 502, "Bad Gateway", f"Could not connect to {host}.")
        with upstream:
            try:
                upstream.settimeout(IDLE_TIMEOUT)
                if method == b"CONNECT":
                    client.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
                if first_bytes:
                    upstream.sendall(first_bytes)
                _relay(client, upstream)
            except OSError:
                pass
        return None


class _Server(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True
    block_on_close = False


class EgressProxy:
    """`guard` needs one method: `addresses(host) -> list[str]`, raising BlockedAddress."""

    def __init__(self, guard) -> None:
        self.guard = guard
        self.token = secrets.token_hex(8)       # unguessable, so a site cannot forge a reply
        self._server: _Server | None = None
        self._blocked: set[str] = set()
        self._lock = threading.Lock()

    def start(self) -> str:
        """Start listening if not already, and return the proxy's URL."""
        with self._lock:
            if self._server is None:
                server = _Server(("127.0.0.1", 0), _Handler)
                server.owner = self                         # type: ignore[attr-defined]
                threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.1},
                                 daemon=True).start()
                self._server = server
            return f"http://127.0.0.1:{self._server.server_address[1]}"

    def stop(self) -> None:
        with self._lock:
            server, self._server = self._server, None
        if server is not None:
            server.shutdown()
            server.server_close()

    def note_blocked(self, host: str) -> None:
        with self._lock:
            self._blocked.add(host.strip("[]").lower())

    def was_blocked(self, host: str) -> bool:
        """Whether a connection to `host` has been refused since this proxy was created."""
        with self._lock:
            return (host or "").strip("[]").lower() in self._blocked
