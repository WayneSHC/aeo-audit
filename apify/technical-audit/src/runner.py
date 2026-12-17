#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = ["httpx>=0.27", "protego>=0.3", "beautifulsoup4>=4.12"]
# ///
"""Audit one site: its first page, and optionally more pages from its sitemap.

This is the Actor's whole workflow without anything Apify-specific, so it can be
run and tested from a checkout:

    uv run --script runner.py https://example.com --max-pages 3

Each audited page becomes one JSON line on stdout. `main.py` wraps the same
`audit_site` generator with the Apify SDK (input, dataset, charging).

Per start URL:

1. Fetch the page. If it does not load, is not HTML, or leads to a non-public
   address, report that and stop: nothing below would mean anything.
2. Read robots.txt and the sitemap once for the site.
3. Run the skill's `audit.py` on the page. Live AI-crawler requests are made for
   this first page only; they answer a question about the site, and repeating
   them per page would multiply the requests sent to someone else's server.
4. Measure the page's tags and headers, and turn everything into one row.
5. Repeat 3 and 4, without the live requests, for further pages from the sitemap.

Every outgoing request, including the ones `audit.py` makes and every redirect
hop, passes through `netguard` first, and every connection, the headless
browser's included, is made by `egress_proxy` to an address that was just
vetted. Each request also has a size cap and a deadline (`BoundedTransport`),
and each page a time allowance, so one stalling site cannot hold up a run.

Within a run no page is audited twice, and a site's live AI-crawler requests are
made once however many of its URLs are listed.
"""

from __future__ import annotations

import argparse
import codecs
import json
import re
import sys
import threading
import time
import traceback
import zlib
from pathlib import Path
from typing import Callable, Iterator

import httpx

HERE = Path(__file__).resolve().parent
if (HERE / "audit.py").exists():            # a built Actor: the skill's scripts sit beside us
    SKILL_SCRIPTS = HERE
else:                                       # a checkout: use the skill's own copy
    SKILL_SCRIPTS = HERE.parents[2] / "skills" / "aeo-technical-audit" / "scripts"
    sys.path.insert(0, str(SKILL_SCRIPTS))
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import actor_extras  # noqa: E402
import actor_input  # noqa: E402
import audit  # noqa: E402
import egress_proxy  # noqa: E402
import findings  # noqa: E402
import netguard  # noqa: E402
import onpage  # noqa: E402
import sitemap  # noqa: E402

MAX_HTML_BYTES = 5_000_000
# One byte more than a page may be, so "too large" can still be told from "exactly at the limit".
MAX_RESPONSE_BYTES = MAX_HTML_BYTES + 1
MAX_ROBOTS_BYTES = 500_000
# A whole request, from connecting to the last byte, may take this many read timeouts.
HARD_LIMIT_TIMEOUTS = 2.0
# Time allowed for one page's checks: this many read timeouts for robots.txt and the
# page, plus so many seconds for each live AI-crawler request. A healthy site needs a
# fraction of it; a site that stalls every request is stopped when it runs out.
PAGE_AUDIT_TIMEOUTS = 6.0
PROBE_SECS_PER_REQUEST = 12.0
# How many page responses are kept for replay (robots.txt is kept besides).
REPLAY_KEEP = 3
NO_FILTER = "The local request filter could not be started, so no request was made."
_BODY_HEADERS = frozenset({"content-encoding", "content-length", "transfer-encoding"})
_KEPT_EXTENSIONS = ("http_version", "reason_phrase")
ACCEPT_HTML = "text/html,application/xhtml+xml,*/*;q=0.8"

_META_CHARSET = re.compile(rb"""<meta[^>]+charset\s*=\s*["']?\s*([A-Za-z0-9_.:-]+)""",
                           re.IGNORECASE)
_UTF8_BOM = codecs.BOM_UTF8


class PageError(Exception):
    """The page could not be audited. The message is shown to the user as written."""

    def __init__(self, message: str, *, status: int | None = None,
                 final_url: str | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.final_url = final_url


def sniff_encoding(body: bytes) -> str:
    """The encoding a page declares in its own HTML when the server's header does not.

    Plenty of pages in Big5, Shift_JIS or GBK announce their charset only in a
    <meta> tag. Decoding those as UTF-8 turns every title and heading into
    replacement characters, so the declaration is honoured when it names a codec
    Python knows.
    """
    if body.startswith(_UTF8_BOM):
        return "utf-8-sig"
    match = _META_CHARSET.search(body[:4096])
    if match:
        name = match.group(1).decode("ascii", "replace")
        try:
            return codecs.lookup(name).name
        except LookupError:
            pass
    return "utf-8"


class BlockedRequest(netguard.BlockedAddress, httpx.RequestError):
    """A request refused because it would not have gone to a public address."""

    def __init__(self, message: str, request=None) -> None:
        httpx.RequestError.__init__(self, message, request=request)


class OverBudget(Exception):
    """The time allowed for one page's checks ran out.

    Deliberately not an httpx error. `audit.py` reads those as "this crawler was
    blocked", and running out of time says nothing about the site's rules.
    """


class Budget:
    """A wall-clock allowance for the requests of one page's audit."""

    def __init__(self) -> None:
        self._deadline: float | None = None
        self.tripped = False

    def start(self, seconds: float) -> None:
        self._deadline = time.monotonic() + seconds
        self.tripped = False

    def clear(self) -> None:
        self._deadline = None

    def remaining(self) -> float | None:
        """Seconds left, or None when no allowance is running."""
        return None if self._deadline is None else self._deadline - time.monotonic()


class _Deflate:
    """`deflate` arrives zlib-wrapped, as the RFC says, or raw, as some servers send it."""

    def __init__(self) -> None:
        self._inner = zlib.decompressobj()
        self._first = True

    def decompress(self, data: bytes, max_length: int) -> bytes:
        if self._first:
            self._first = False
            try:
                return self._inner.decompress(data, max_length)
            except zlib.error:
                self._inner = zlib.decompressobj(-zlib.MAX_WBITS)
        return self._inner.decompress(data, max_length)

    @property
    def unconsumed_tail(self) -> bytes:
        return self._inner.unconsumed_tail

    @property
    def eof(self) -> bool:
        return self._inner.eof


def _decoder(encoding: str):
    """A decompressor for one Content-Encoding, or None when the body is sent as is."""
    name = encoding.strip().lower()
    if name in ("", "identity"):
        return None
    if name in ("gzip", "x-gzip"):
        return zlib.decompressobj(zlib.MAX_WBITS | 16)
    if name == "deflate":
        return _Deflate()
    raise httpx.DecodingError(f"The response uses a content encoding this tool does not "
                              f"read ({name[:40]!r}).")


def _read_body(stream, encoding: str, limit: int) -> bytes:
    """The decoded body, cut off at `limit` bytes.

    The limit applies after decompression, so neither a huge download nor a few
    kilobytes that unpack to gigabytes can exhaust memory.
    """
    decoder = _decoder(encoding)
    out = bytearray()
    for chunk in stream:
        if decoder is None:
            out += chunk
        else:
            data = chunk
            try:
                while data and len(out) < limit and not decoder.eof:
                    out += decoder.decompress(data, limit - len(out))
                    data = decoder.unconsumed_tail
            except zlib.error as exc:
                raise httpx.DecodingError(
                    f"The response body could not be decompressed ({exc}).") from None
        if len(out) >= limit:
            break
    return bytes(out[:limit])


class _ProxyReply(Exception):
    """The filtering proxy answered in the site's place (plain-HTTP requests only)."""

    def __init__(self, status: int) -> None:
        super().__init__(status)
        self.status = status


def _refusal(request, blocked: bool) -> Exception:
    host = request.url.host
    if blocked:
        return BlockedRequest(f"{host} is a non-public address.", request=request)
    return httpx.ConnectError(f"Could not connect to {host}.", request=request)


def _response(saved: tuple) -> httpx.Response:
    status, headers, body, extensions = saved
    return httpx.Response(status, headers=headers, content=body, extensions=dict(extensions))


class BoundedTransport(httpx.BaseTransport):
    """Puts limits on every request, whoever makes it: this module or `audit.py`.

    - The connection is made by the filtering proxy, to a vetted address.
    - The body is read here, decompressed with a cap (`MAX_RESPONSE_BYTES`).
    - The whole exchange, from connecting to the last byte, has a deadline. httpx's
      own timeouts only limit each wait, so a server sending one byte at a time
      would otherwise hold a request open indefinitely.
    - Only gzip and deflate are asked for; those can be decompressed with a cap
      using the standard library alone.
    - A browser-like GET for something already fetched is answered from `net.kept`.
    """

    def __init__(self, net: "Net", inner: httpx.BaseTransport) -> None:
        self._net = net
        self._inner = inner

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        net = self._net
        key = str(request.url)
        replayable = (request.method == "GET"
                      and request.headers.get("user-agent") == audit.BROWSER_UA)
        if replayable and key in net.kept:
            return _response(net.kept[key])

        left = net.budget.remaining()
        if left is not None and left <= 0:
            net.budget.tripped = True
            raise OverBudget("the time allowed for this page ran out")
        read_timeout = (request.extensions.get("timeout") or {}).get("read") or 30.0
        limit = HARD_LIMIT_TIMEOUTS * read_timeout
        by_budget = left is not None and left < limit
        if by_budget:
            limit = left

        request.headers["Accept-Encoding"] = "gzip, deflate"
        box: dict = {}
        worker = threading.Thread(target=self._fetch, args=(request, box), daemon=True)
        worker.start()
        worker.join(limit)
        if worker.is_alive():
            # The worker is left to finish or fail on its own; its connection is
            # closed with the client.
            if by_budget:
                net.budget.tripped = True
                raise OverBudget("the time allowed for this page ran out")
            raise httpx.ReadTimeout(
                f"No complete response within {limit:g} seconds.", request=request)
        if "error" in box:
            raise box["error"]
        if replayable:
            net.keep(key, box["saved"])
        return _response(box["saved"])

    def _fetch(self, request: httpx.Request, box: dict) -> None:
        net = self._net
        try:
            response = self._inner.handle_request(request)
            try:
                if response.headers.get(egress_proxy.REPLY_HEADER) == net.proxy.token:
                    raise _ProxyReply(response.status_code)
                body = _read_body(response.stream, response.headers.get("content-encoding", ""),
                                  MAX_RESPONSE_BYTES)
            finally:
                response.stream.close()
            headers = [(name, value) for name, value in response.headers.multi_items()
                       if name.lower() not in _BODY_HEADERS]
            extensions = {name: response.extensions[name] for name in _KEPT_EXTENSIONS
                          if name in response.extensions}
            box["saved"] = (response.status_code, headers, body, extensions)
        except _ProxyReply as reply:
            box["error"] = _refusal(request, blocked=reply.status == 403)
        except httpx.ProxyError:
            # The proxy turned down a CONNECT: it refused the address or could not reach it.
            host = request.url.raw_host.decode("ascii", "replace")
            box["error"] = _refusal(request, blocked=net.proxy.was_blocked(host))
        except BaseException as exc:  # noqa: BLE001  handed to the calling thread
            box["error"] = exc

    def close(self) -> None:
        self._inner.close()


def _client_class(net: "Net"):
    """An httpx.Client subclass whose every request is vetted, bounded and proxied."""

    def vet(request) -> None:
        # Request hooks run once per hop, so a redirect to a private address is
        # refused before it is followed. The name checked is the one that goes on
        # the wire: httpx shows `url.host` decoded, and a decoded name can map back
        # to a different hostname than the one actually requested.
        try:
            net.guard.check(request.url.raw_host.decode("ascii", "replace"))
        except netguard.BlockedAddress as exc:
            raise BlockedRequest(str(exc), request=request) from None

    class GuardedClient(httpx.Client):
        def __init__(self, *args, **kwargs) -> None:
            hooks = dict(kwargs.pop("event_hooks", None) or {})
            hooks["request"] = [vet, *hooks.get("request", [])]
            kwargs.setdefault("default_encoding", sniff_encoding)
            if "transport" not in kwargs:
                inner = httpx.HTTPTransport(proxy=net.proxy.start(),
                                            verify=kwargs.get("verify", True))
                kwargs["transport"] = BoundedTransport(net, inner)
            super().__init__(*args, event_hooks=hooks, **kwargs)

    return GuardedClient


class Net:
    """What the requests of one site share.

    - `guard` decides which hosts may be reached at all.
    - `proxy` is the local filtering proxy. It makes every connection, to an
      address the guard has just vetted, so a hostname cannot answer one way for
      the check and another way for the connection (DNS rebinding).
    - `budget` is the time allowance of the page being audited.
    - `kept` holds the last few responses to a browser-like GET. `audit.py` asks
      again for the page and for robots.txt; replaying what was already fetched
      means the page is measured from one response, not from two that may differ.
    """

    def __init__(self, guard, proxy) -> None:
        self.guard = guard
        self.proxy = proxy
        self.budget = Budget()
        self.kept: dict[str, tuple] = {}
        self.Client = _client_class(self)

    def keep(self, url: str, saved: tuple) -> None:
        self.kept.pop(url, None)
        self.kept[url] = saved
        pages = [u for u in self.kept if not u.endswith("/robots.txt")]
        for old in pages[:-REPLAY_KEEP]:
            del self.kept[old]


class _GuardedHttpx:
    """Stands in for the httpx module inside audit.py.

    audit.py builds its own clients. Replacing the name `httpx` in its namespace
    with this object makes each of them a guarded client, without changing the
    skill's file and without patching httpx for the rest of the process (the
    Apify SDK talks to its own API over private addresses and must not be caught).
    """

    def __init__(self, client_class) -> None:
        self.Client = client_class

    def __getattr__(self, name: str):
        return getattr(httpx, name)


def _wire(net: Net) -> None:
    audit.httpx = _GuardedHttpx(net.Client)
    audit.audit_extras = actor_extras.Extras(
        actor_extras.find_render_command(SKILL_SCRIPTS / "render_probe.py"), proxy=net.proxy)


def _read_capped(response, limit: int) -> bytes:
    chunks: list[bytes] = []
    size = 0
    for chunk in response.iter_bytes():
        chunks.append(chunk)
        size += len(chunk)
        if size >= limit:
            break
    return b"".join(chunks)[:limit]


def fetch_bytes(client, url: str, limit: int) -> tuple[int | None, bytes]:
    """GET a supporting file (robots.txt, a sitemap). Failure is (None, b""), not an error."""
    try:
        with client.stream("GET", url) as response:
            return response.status_code, _read_capped(response, limit)
    except (httpx.HTTPError, httpx.InvalidURL, netguard.BlockedAddress, ValueError):
        # InvalidURL is not an HTTPError: a mistyped "Sitemap:" line must not end the audit.
        return None, b""


def fetch_page(client, url: str, timeout: float) -> dict:
    try:
        with client.stream("GET", url) as response:
            body = _read_capped(response, MAX_HTML_BYTES + 1)
            status = response.status_code
            final_url = str(response.url)
            headers = [(k, v) for k, v in response.headers.multi_items()]
            chain = [str(hop.url) for hop in response.history]
            content_type = response.headers.get("content-type", "")
            header_charset = response.charset_encoding
    except netguard.BlockedAddress as exc:
        raise PageError(f"Refused to request a non-public address: {exc}") from None
    except httpx.TooManyRedirects:
        raise PageError("The URL redirects too many times to follow.") from None
    except httpx.TimeoutException:
        raise PageError(f"The page did not respond within {timeout:g} seconds.") from None
    except (httpx.HTTPError, httpx.InvalidURL, ValueError) as exc:
        raise PageError(f"The page could not be fetched ({type(exc).__name__}).") from None

    if status >= 400:
        raise PageError(f"The page returned HTTP {status}.", status=status, final_url=final_url)
    kind = content_type.split(";")[0].strip().lower()
    if kind and "html" not in kind:
        shown = kind.encode("ascii", "replace").decode("ascii")[:80]
        raise PageError(f"The URL returned {shown}, not an HTML page.",
                        status=status, final_url=final_url)
    if len(body) > MAX_HTML_BYTES:
        raise PageError("The page is larger than 5 MB, which is more than this audit reads.",
                        status=status, final_url=final_url)

    encoding = sniff_encoding(body)
    if header_charset:
        try:
            encoding = codecs.lookup(header_charset).name
        except LookupError:
            pass
    return {"status": status, "final_url": final_url, "headers": headers,
            "redirect_chain": chain, "html": body.decode(encoding, errors="replace")}


def _span(seconds: float) -> str:
    if seconds < 90:
        whole = max(1, round(seconds))
        return f"{whole} second" + ("" if whole == 1 else "s")
    return f"{round(seconds / 60)} minutes"


def _audit_page(net: Net, url: str, page: dict, cfg: dict, sitemap_info: dict | None, *,
                entry: bool, probe: bool, over_budget: bool = False):
    final_url = page["final_url"]
    # The cheap measurement first: if it cannot be done, minutes of live requests
    # should not have been spent on the page.
    facts = onpage.analyze(page["html"], url=final_url, status=page["status"],
                           headers=page["headers"], redirect_chain=page["redirect_chain"])

    timeout = float(cfg["timeout_secs"])
    live_requests = len(audit.load_bots()["bots"]) * cfg["probe_confirmations"] if probe else 0
    allowed = PAGE_AUDIT_TIMEOUTS * timeout + live_requests * PROBE_SECS_PER_REQUEST
    net.budget.start(allowed)
    try:
        raw = audit.audit(final_url, timeout, not cfg["render_check"],
                          not probe, None, confirm=cfg["probe_confirmations"])
    except OverBudget:
        return findings.error_row(
            url, "The site answered too slowly: the checks for this page were stopped when "
                 f"they ran out of the time allowed for them ({_span(allowed)}).",
            http_status=page["status"], final_url=final_url), None
    except netguard.BlockedAddress as exc:
        return findings.error_row(url, f"Refused to request a non-public address: {exc}",
                                  http_status=page["status"], final_url=final_url), None
    except httpx.HTTPError as exc:
        return findings.error_row(url, f"The audit requests failed ({type(exc).__name__}).",
                                  http_status=page["status"], final_url=final_url), None
    finally:
        net.budget.clear()

    row = findings.build_row(url, raw, facts, sitemap_info if entry else None,
                             is_site_entry=entry, render_requested=cfg["render_check"],
                             ai_check_requested=probe)
    if entry and over_budget:
        for finding in row["findings"]:
            if finding["check"] == "site.ai_crawlers_live":
                finding["message"] = ("Live AI-crawler requests were skipped because the "
                                      "run's spending limit does not cover them.")
    return row, raw


def audit_site(start_url: str, cfg: dict, *, can_probe: Callable[[], bool] | None = None,
               seen: set | None = None, sites: dict | None = None,
               done: int = 0) -> Iterator[tuple[dict, dict | None]]:
    """Yield `(row, raw_audit)` for the start page, then for pages from its sitemap.

    `cfg` is the result of `actor_input.normalise_input`, optionally with
    `allow_hosts`. `raw_audit` is None for a page that could not be audited.

    `can_probe` is asked once, just before the live AI-crawler requests, whether
    they may go ahead; the Actor uses it to respect the run's spending limit.

    `seen` and `sites` belong to the caller and last for the whole run, so that
    no page is audited twice and no site is probed twice however the start URLs
    overlap. `seen` holds pages already handled (in the form `onpage.comparable`
    gives). `sites` maps each origin whose site-level checks have been done to
    the start URL that was its first page. A later start URL on the same origin
    is audited as one more page of that site: no second round of live requests,
    no further pages from the sitemap.

    `done` is how many rows this start URL produced in an earlier process of the
    same run that was interrupted. Those pages are not audited again.
    """
    seen = set() if seen is None else seen
    sites = {} if sites is None else sites
    guard = netguard.Guard(allow_hosts=cfg.get("allow_hosts", ()))
    proxy = egress_proxy.EgressProxy(guard)
    try:
        yield from _audit_site(start_url, cfg, Net(guard, proxy), can_probe, seen, sites, done)
    finally:
        proxy.stop()


def _audit_site(start_url: str, cfg: dict, net: Net, can_probe: Callable[[], bool] | None,
                seen: set, sites: dict, done: int):
    timeout = float(cfg["timeout_secs"])
    extra_wanted = cfg["max_pages_per_site"] - 1
    start_key = onpage.comparable(start_url)
    if done:
        if done - 1 >= extra_wanted:
            return                  # everything this start URL may produce is already out
    elif start_key in seen:
        return                      # audited earlier in this run, as part of another site

    try:
        net.proxy.start()
    except OSError:
        # Requests that skip the filter would be the unsafe way to carry on.
        if not done:
            yield findings.error_row(start_url, NO_FILTER), None
        return
    _wire(net)

    def guarded(label: str, fn, *args, **kwargs):
        """One page failing in an unforeseen way must not take the batch with it."""
        try:
            return fn(*args, **kwargs)
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc(file=sys.stderr)
            return findings.error_row(
                label, f"An unexpected error stopped the audit of this page "
                       f"({type(exc).__name__})."), None

    with net.Client(follow_redirects=True, timeout=timeout,
                    headers={"User-Agent": audit.BROWSER_UA, "Accept": ACCEPT_HTML}) as client:
        try:
            page = fetch_page(client, start_url, timeout)
        except PageError as exc:
            if not done:
                seen.add(start_key)
                yield findings.error_row(start_url, str(exc), http_status=exc.status,
                                         final_url=exc.final_url), None
            return

        final_key = onpage.comparable(page["final_url"])
        origin = audit.origin_of(page["final_url"])
        if done:
            if sites.get(origin) != start_key:
                return              # it was a single page of a site entered elsewhere
        else:
            already = final_key in seen
            seen.update((start_key, final_key))
            if already:
                return              # the same page, reached under another address
            if origin in sites:
                yield guarded(start_url, _audit_page, net, start_url, page, cfg, None,
                              entry=False, probe=False)
                return
            sites[origin] = start_key

        status, robots_bytes = fetch_bytes(client, origin + "/robots.txt", MAX_ROBOTS_BYTES)
        robots_body = robots_bytes.decode("utf-8", "replace") if status == 200 else None
        # Two spare candidates: the sitemap usually lists the start page itself.
        sitemap_info = sitemap.discover_pages(
            lambda url: fetch_bytes(client, url, sitemap.MAX_BYTES), origin, robots_body,
            limit=extra_wanted + 2 if extra_wanted else 0)

        if not done:
            wanted = bool(cfg["check_ai_crawlers"])
            probe = wanted and (can_probe is None or bool(can_probe()))
            yield guarded(start_url, _audit_page, net, start_url, page, cfg, sitemap_info,
                          entry=True, probe=probe, over_budget=wanted and not probe)

        taken = max(done - 1, 0)
        for candidate in sitemap_info["pages"]:
            if taken >= extra_wanted:
                break
            try:
                url = actor_input.normalise_url(candidate,
                                                allow_private=bool(net.guard.allow_hosts))
            except ValueError:
                continue
            key = onpage.comparable(url)
            if key in seen:
                continue
            seen.add(key)
            try:
                page = fetch_page(client, url, timeout)
            except PageError as exc:
                taken += 1   # a broken page still uses up its place: no unbounded retries
                yield findings.error_row(url, str(exc), http_status=exc.status,
                                         final_url=exc.final_url), None
                continue
            final_key = onpage.comparable(page["final_url"])
            if final_key != key:
                if final_key in seen:
                    continue        # redirects to a page already audited: not a new page
                seen.add(final_key)
            taken += 1
            yield guarded(url, _audit_page, net, url, page, cfg, None, entry=False, probe=False)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="SEO and AI-readiness technical audit. Prints one JSON row per page.")
    ap.add_argument("urls", nargs="+", metavar="URL")
    ap.add_argument("--max-pages", type=int, default=actor_input.LIMITS["maxPagesPerSite"][2],
                    help="pages per site; pages after the first come from the sitemap")
    ap.add_argument("--no-ai-check", action="store_true",
                    help="skip the live requests made as AI crawler user agents")
    ap.add_argument("--confirm", type=int, default=actor_input.LIMITS["probeConfirmations"][2],
                    help="live requests per AI crawler")
    ap.add_argument("--no-render", action="store_true",
                    help="skip the rendered comparison (needs Chromium)")
    ap.add_argument("--timeout", type=int, default=actor_input.LIMITS["timeoutSecs"][2])
    ap.add_argument("--allow-host", action="append", default=[], metavar="HOST",
                    help="a private host that may be requested, for testing against a "
                         "local server; repeatable")
    args = ap.parse_args(argv)

    try:
        cfg = actor_input.normalise_input(
            {"urls": args.urls, "maxPagesPerSite": args.max_pages,
             "checkAiCrawlers": not args.no_ai_check, "probeConfirmations": args.confirm,
             "renderCheck": not args.no_render, "timeoutSecs": args.timeout},
            allow_private=bool(args.allow_host))
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    cfg["allow_hosts"] = frozenset(args.allow_host)

    seen: set = set()
    sites: dict = {}
    for url in cfg["urls"]:
        for row, _raw in audit_site(url, cfg, seen=seen, sites=sites):
            print(json.dumps(row), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
