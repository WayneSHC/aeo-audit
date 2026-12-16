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
hop, passes through `netguard` first. The headless browser cannot be vetted
request by request, so all of its traffic goes through `egress_proxy`.
"""

from __future__ import annotations

import argparse
import codecs
import json
import re
import sys
import traceback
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
MAX_ROBOTS_BYTES = 500_000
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


def guarded_client_class(guard: netguard.Guard):
    """An httpx.Client subclass that asks `guard` before every request it sends."""

    class BlockedRequest(netguard.BlockedAddress, httpx.RequestError):
        def __init__(self, message: str, request=None) -> None:
            httpx.RequestError.__init__(self, message, request=request)

    def vet(request) -> None:
        # Request hooks run once per hop, so a redirect to a private address is
        # refused before it is followed.
        try:
            guard.check(request.url.host)
        except netguard.BlockedAddress as exc:
            raise BlockedRequest(str(exc), request=request) from None

    class GuardedClient(httpx.Client):
        def __init__(self, *args, **kwargs) -> None:
            hooks = dict(kwargs.pop("event_hooks", None) or {})
            hooks["request"] = [vet, *hooks.get("request", [])]
            kwargs.setdefault("default_encoding", sniff_encoding)
            super().__init__(*args, event_hooks=hooks, **kwargs)

    return GuardedClient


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


def _wire(guard: netguard.Guard, proxy: egress_proxy.EgressProxy):
    client_class = guarded_client_class(guard)
    audit.httpx = _GuardedHttpx(client_class)
    audit.audit_extras = actor_extras.Extras(
        actor_extras.find_render_command(SKILL_SCRIPTS / "render_probe.py"), proxy=proxy)
    return client_class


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
    except (httpx.HTTPError, netguard.BlockedAddress, ValueError):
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
    except (httpx.HTTPError, ValueError) as exc:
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


def _audit_page(url: str, page: dict, cfg: dict, sitemap_info: dict | None, *,
                entry: bool, probe: bool, over_budget: bool = False):
    final_url = page["final_url"]
    try:
        raw = audit.audit(final_url, float(cfg["timeout_secs"]), not cfg["render_check"],
                          not probe, None, confirm=cfg["probe_confirmations"])
    except netguard.BlockedAddress as exc:
        return findings.error_row(url, f"Refused to request a non-public address: {exc}",
                                  http_status=page["status"], final_url=final_url), None
    except httpx.HTTPError as exc:
        return findings.error_row(url, f"The audit requests failed ({type(exc).__name__}).",
                                  http_status=page["status"], final_url=final_url), None

    facts = onpage.analyze(page["html"], url=final_url, status=page["status"],
                           headers=page["headers"], redirect_chain=page["redirect_chain"])
    row = findings.build_row(url, raw, facts, sitemap_info if entry else None,
                             is_site_entry=entry, render_requested=cfg["render_check"],
                             ai_check_requested=probe)
    if entry and over_budget:
        for finding in row["findings"]:
            if finding["check"] == "site.ai_crawlers_live":
                finding["message"] = ("Live AI-crawler requests were skipped because the "
                                      "run's spending limit does not cover them.")
    return row, raw


def audit_site(start_url: str, cfg: dict, *,
               can_probe: Callable[[], bool] | None = None) -> Iterator[tuple[dict, dict | None]]:
    """Yield `(row, raw_audit)` for the start page, then for pages from its sitemap.

    `cfg` is the result of `actor_input.normalise_input`, optionally with
    `allow_hosts`. `raw_audit` is None for a page that could not be audited.
    `can_probe` is asked once, just before the live AI-crawler requests, whether
    they may go ahead; the Actor uses it to respect the run's spending limit.
    """
    guard = netguard.Guard(allow_hosts=cfg.get("allow_hosts", ()))
    proxy = egress_proxy.EgressProxy(guard)      # starts on first use, by the render probe
    try:
        yield from _audit_site(start_url, cfg, guard, proxy, can_probe)
    finally:
        proxy.stop()


def _audit_site(start_url: str, cfg: dict, guard: netguard.Guard,
                proxy: egress_proxy.EgressProxy, can_probe: Callable[[], bool] | None):
    client_class = _wire(guard, proxy)
    timeout = float(cfg["timeout_secs"])
    extra_wanted = cfg["max_pages_per_site"] - 1

    def guarded(label: str, fn, *args, **kwargs):
        """One page failing in an unforeseen way must not take the batch with it."""
        try:
            return fn(*args, **kwargs)
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc(file=sys.stderr)
            return findings.error_row(
                label, f"An unexpected error stopped the audit of this page "
                       f"({type(exc).__name__})."), None

    with client_class(follow_redirects=True, timeout=timeout,
                      headers={"User-Agent": audit.BROWSER_UA, "Accept": ACCEPT_HTML}) as client:
        try:
            page = fetch_page(client, start_url, timeout)
        except PageError as exc:
            yield findings.error_row(start_url, str(exc), http_status=exc.status,
                                     final_url=exc.final_url), None
            return

        origin = audit.origin_of(page["final_url"])
        status, robots_bytes = fetch_bytes(client, origin + "/robots.txt", MAX_ROBOTS_BYTES)
        robots_body = robots_bytes.decode("utf-8", "replace") if status == 200 else None
        # Two spare candidates: the sitemap usually lists the start page itself.
        sitemap_info = sitemap.discover_pages(
            lambda url: fetch_bytes(client, url, sitemap.MAX_BYTES), origin, robots_body,
            limit=extra_wanted + 2 if extra_wanted else 0)

        wanted = bool(cfg["check_ai_crawlers"])
        probe = wanted and (can_probe is None or bool(can_probe()))
        yield guarded(start_url, _audit_page, start_url, page, cfg, sitemap_info,
                      entry=True, probe=probe, over_budget=wanted and not probe)

        seen = {onpage.comparable(start_url), onpage.comparable(page["final_url"])}
        taken = 0
        for candidate in sitemap_info["pages"]:
            if taken >= extra_wanted:
                break
            try:
                url = actor_input.normalise_url(candidate,
                                                allow_private=bool(guard.allow_hosts))
            except ValueError:
                continue
            key = onpage.comparable(url)
            if key in seen:
                continue
            seen.add(key)
            taken += 1       # a broken page still uses up its place: no unbounded retries
            try:
                page = fetch_page(client, url, timeout)
            except PageError as exc:
                yield findings.error_row(url, str(exc), http_status=exc.status,
                                         final_url=exc.final_url), None
                continue
            yield guarded(url, _audit_page, url, page, cfg, None, entry=False, probe=False)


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

    for url in cfg["urls"]:
        for row, _raw in audit_site(url, cfg):
            print(json.dumps(row), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
