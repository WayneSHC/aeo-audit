"""Find a site's sitemap and take the first pages from it. Standard library only.

Used for two things: reporting whether a sitemap exists, and picking which pages
to audit when a run asks for more than one page per site. This is not a crawler.
It reads what the site itself lists, in the order the site lists it, and stops.

Sitemaps are untrusted input that can be very large, so every step is bounded:
bytes read, bytes decompressed, sitemaps opened. `<loc>` values are pulled out by
plain string search rather than an XML parser, which sidesteps entity expansion
and keeps the cost linear in the size of the file.
"""

from __future__ import annotations

import html
import re
import zlib
from typing import Callable
from urllib.parse import urlsplit

MAX_BYTES = 5_000_000        # of sitemap text, after decompression
MAX_CHILD_SITEMAPS = 3       # children opened from one sitemap index
MAX_CANDIDATES = 3           # sitemap URLs tried per site
MAX_LOCS = 50_000            # the protocol's own per-file limit

_SITEMAP_LINE = re.compile(r"^[ \t]*sitemap[ \t]*:[ \t]*(\S+)", re.IGNORECASE | re.MULTILINE)
_GZIP_MAGIC = b"\x1f\x8b"

Fetch = Callable[[str], "tuple[int | None, bytes]"]


def _is_http(url: str) -> bool:
    return url[:7].lower() == "http://" or url[:8].lower() == "https://"


def sitemaps_from_robots(robots_body: str | None) -> list[str]:
    if not robots_body:
        return []
    found = [m.group(1) for m in _SITEMAP_LINE.finditer(robots_body)]
    return list(dict.fromkeys(u for u in found if _is_http(u)))


def decode_body(data: bytes, limit: int = MAX_BYTES) -> str:
    """Bytes of a sitemap response as text, never more than `limit` bytes of it.

    `.xml.gz` sitemaps arrive as raw gzip. The decompressor is told the limit, so a
    small file that expands to gigabytes costs `limit` bytes of memory, not gigabytes.
    """
    if data[:2] == _GZIP_MAGIC:
        try:
            data = zlib.decompressobj(16 + zlib.MAX_WBITS).decompress(data, limit)
        except zlib.error:
            return ""
    else:
        data = data[:limit]
    return data.decode("utf-8-sig", errors="replace")


def _locs(text: str) -> list[str]:
    out: list[str] = []
    pos = 0
    while len(out) < MAX_LOCS:
        start = text.find("<loc>", pos)
        if start < 0:
            break
        end = text.find("</loc>", start)
        if end < 0:
            break
        raw = text[start + 5:end].strip()
        pos = end + 6
        if raw.startswith("<![CDATA[") and raw.endswith("]]>"):
            value = raw[9:-3].strip()
        elif "<" in raw:
            continue          # an unclosed <loc> swallowed the next tag; not a URL
        else:
            value = html.unescape(raw).strip()
        if value:
            out.append(value)
    return out


def parse_sitemap(text: str) -> tuple[str, list[str]]:
    """Return ("urlset" | "index" | "unknown", the <loc> values in file order)."""
    if "<sitemapindex" in text:
        return "index", _locs(text)
    if "<urlset" in text:
        return "urlset", _locs(text)
    return "unknown", []


def discover_pages(fetch: Fetch, origin: str, robots_body: str | None, limit: int) -> dict:
    """Locate the site's sitemap and return up to `limit` same-host page URLs from it.

    `fetch(url)` returns `(status, body)`, with status None when the request failed.
    `url_count` is how many distinct same-host URLs were seen in the sitemaps that
    were opened; for a sitemap index that is a lower bound, not the size of the site.
    """
    host = (urlsplit(origin).hostname or "").lower()
    listed = sitemaps_from_robots(robots_body)
    source = "robots.txt" if listed else "default"
    candidates = (listed or [origin.rstrip("/") + "/sitemap.xml"])[:MAX_CANDIDATES]

    pages: dict[str, None] = {}

    def keep(locs: list[str]) -> None:
        for loc in locs:
            if not _is_http(loc):
                continue
            try:
                loc_host = (urlsplit(loc).hostname or "").lower()
            except ValueError:
                continue
            if loc_host == host:
                pages.setdefault(loc, None)

    first_status: int | None = None
    for index, candidate in enumerate(candidates):
        status, body = fetch(candidate)
        if index == 0:
            first_status = status
        if status != 200:
            continue
        kind, locs = parse_sitemap(decode_body(body))
        if kind == "unknown":
            continue          # a 200 that is not a sitemap: usually a soft-404 page
        if kind == "urlset":
            keep(locs)
        else:
            for child in [u for u in locs if _is_http(u)][:MAX_CHILD_SITEMAPS]:
                if len(pages) >= limit:
                    break
                child_status, child_body = fetch(child)
                if child_status != 200:
                    continue
                child_kind, child_locs = parse_sitemap(decode_body(child_body))
                if child_kind == "urlset":   # an index inside an index is not followed
                    keep(child_locs)
        return {"sitemap_url": candidate, "source": source, "status": 200,
                "url_count": len(pages), "pages": list(pages)[:max(0, limit)]}

    return {"sitemap_url": None, "source": source, "status": first_status,
            "url_count": 0, "pages": []}
