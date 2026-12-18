"""Actor input validation. Standard library only.

Everything the Actor does with a run's input goes through `normalise_input`, so
the limits live in one place: here, and in `.actor/input_schema.json`, which the
tests keep in step with `LIMITS`.

Error messages are English and written for the person filling in the input form.
"""

from __future__ import annotations

import ipaddress
import re
from urllib.parse import urlsplit, urlunsplit

MAX_URLS = 100

# input field -> (minimum, maximum, default)
LIMITS = {
    "maxPagesPerSite": (1, 50, 1),
    "probeConfirmations": (1, 5, 3),
    "timeoutSecs": (5, 60, 25),
}
FLAGS = {"checkAiCrawlers": True, "renderCheck": True}

_OUTPUT_KEYS = {
    "maxPagesPerSite": "max_pages_per_site",
    "probeConfirmations": "probe_confirmations",
    "timeoutSecs": "timeout_secs",
    "checkAiCrawlers": "check_ai_crawlers",
    "renderCheck": "render_check",
}

_PRIVATE_SUFFIXES = (".localhost", ".local", ".internal", ".lan", ".home", ".intranet")
# A last label that is all digits or 0x-hex is never a real top-level domain; resolvers
# read such hosts as addresses ("0x7f.0.0.1", "2130706433"), so treat them as addresses.
_NUMERIC_LABEL = re.compile(r"^(?:[0-9]+|0x[0-9a-f]*)$")
_LABEL = re.compile(r"^[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9_])?$")
_MAX_HOST_CHARS = 253


def as_ip(host: str):
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return None
    return getattr(ip, "ipv4_mapped", None) or ip


# The NAT64 well-known prefix (RFC 6052): the last 32 bits are an IPv4 address.
_NAT64 = ipaddress.ip_network("64:ff9b::/96")


def is_public_ip(ip) -> bool:
    """Whether an address, as `as_ip` returns it, is on the public internet.

    Some IPv6 addresses only wrap an IPv4 address: through a NAT64 or 6to4 gateway
    the traffic ends up at the IPv4 address inside. Such an address is public only
    if the one inside is public too. Which of these ranges `is_global` already
    rejects differs between Python versions, so they are checked here.
    """
    if not ip.is_global or ip.is_multicast:
        return False
    if ip.version == 6:
        inner = ip.sixtofour
        if inner is None and ip in _NAT64:
            inner = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
        if inner is not None and (not inner.is_global or inner.is_multicast):
            return False
    return True


def wire_host(host: str) -> str:
    """The hostname exactly as it goes on the wire: ASCII, lower case, no trailing dot.

    Every check below runs on this form, and this form is what the normalised URL
    carries, so the HTTP client has nothing left to reinterpret. Checking the text
    as typed is not enough: resolvers and IDNA fold full-width letters to ASCII,
    read "\u3002" as a dot and ignore a trailing dot, so "foo.internal." or a
    full-width "localhost" would pass a naive suffix check and still reach an
    internal host.

    IDNA here is Python's built-in codec (the 2003 rules). A handful of names differ
    under the 2008 rules, the German sharp s being the usual example; anyone with
    such a domain can enter its punycode form, which passes through unchanged.
    """
    if as_ip(host) is not None:          # an address literal, IPv6 included
        return host.lower()
    try:
        ascii_host = host.encode("idna").decode("ascii").lower()
    except UnicodeError:
        raise ValueError(f"Not a valid hostname: {host!r}.") from None
    if ascii_host.endswith("."):
        ascii_host = ascii_host[:-1]
    if as_ip(ascii_host) is not None:    # full-width digits fold into an address
        return ascii_host
    labels = ascii_host.split(".")
    if len(ascii_host) > _MAX_HOST_CHARS or not all(_LABEL.match(label) for label in labels):
        raise ValueError(f"Not a valid hostname: {host!r}.")
    return ascii_host


def is_public_host(host: str) -> bool:
    """Whether a `wire_host` result names something on the public internet.

    This judges the name only. What the name resolves to, and where a redirect
    leads, is checked at request time by `netguard`.
    """
    ip = as_ip(host)
    if ip is not None:
        return is_public_ip(ip)
    if host == "localhost" or host.endswith(_PRIVATE_SUFFIXES):
        return False
    labels = host.split(".")
    if len(labels) < 2:
        return False
    return not _NUMERIC_LABEL.match(labels[-1])


def normalise_url(value, allow_private: bool = False) -> str:
    if not isinstance(value, str):
        raise ValueError(f"Each URL must be a string, got {type(value).__name__}.")
    text = value.strip()
    if not text:
        raise ValueError("A URL is empty.")
    if "://" not in text:
        if re.match(r"^[a-z][a-z0-9+.-]*:(?!\d)", text, re.IGNORECASE):
            raise ValueError(f"Only http and https URLs can be audited: {text!r}.")
        text = "https://" + text
    try:
        parts = urlsplit(text)
        host = parts.hostname
        port = parts.port
    except ValueError as exc:
        raise ValueError(f"Not a valid URL: {text!r} ({exc}).") from None
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        raise ValueError(f"Only http and https URLs can be audited: {text!r}.")
    if not host:
        raise ValueError(f"The URL has no hostname: {text!r}.")
    if parts.username is not None or parts.password is not None:
        raise ValueError("URLs with an embedded username or password are not accepted.")
    host = wire_host(host)
    if not allow_private and not is_public_host(host):
        raise ValueError(
            f"{host!r} is not a public hostname. Private, loopback and internal "
            "addresses cannot be audited.")
    netloc = f"[{host}]" if ":" in host else host
    if port is not None:
        netloc += f":{port}"
    return urlunsplit((scheme, netloc, parts.path, parts.query, ""))


def normalise_input(raw, allow_private: bool = False) -> dict:
    if not isinstance(raw, dict):
        raise ValueError("The input must be a JSON object.")

    urls = raw.get("urls")
    if not isinstance(urls, list) or not urls:
        raise ValueError("urls must be a non-empty list of page URLs.")
    if len(urls) > MAX_URLS:
        raise ValueError(f"urls has {len(urls)} entries; the limit is {MAX_URLS} per run.")
    seen: dict[str, None] = {}
    for item in urls:
        if isinstance(item, dict):
            item = item.get("url")
        seen.setdefault(normalise_url(item, allow_private), None)

    out: dict = {"urls": list(seen)}
    for name, (low, high, default) in LIMITS.items():
        value = raw.get(name, default)
        # bool is a subclass of int; `true` for a page count is a mistake, not 1.
        if type(value) is not int or not low <= value <= high:
            raise ValueError(f"{name} must be a whole number from {low} to {high}.")
        out[_OUTPUT_KEYS[name]] = value
    for name, default in FLAGS.items():
        value = raw.get(name, default)
        if not isinstance(value, bool):
            raise ValueError(f"{name} must be true or false.")
        out[_OUTPUT_KEYS[name]] = value
    return out
