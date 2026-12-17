"""On-page SEO measurements for one HTML document. Standard library only.

This module measures; it does not judge. `analyze` returns what is on the page
(the title, how many there are, where the canonical points) and `findings.py`
decides what is worth telling the reader. Keeping the two apart means every
conclusion can be traced back to a number here.

Content, structured data and the AI-crawler checks are not repeated here: those
numbers come from the skill's `audit.py`, which stays the single source for them.
"""

from __future__ import annotations

import re
import unicodedata
from html.parser import HTMLParser
from urllib.parse import quote, urljoin, urlsplit, urlunsplit

# A noindex aimed at one of these applies to a search engine most sites care about.
# A noindex aimed at some other named crawler is kept in the raw values but does not
# make the page "not indexable".
MAJOR_AGENTS = ("googlebot", "bingbot")
ROBOTS_META_NAMES = ("robots",) + MAJOR_AGENTS
# X-Robots-Tag directives that carry a value after a colon. Without this list,
# "unavailable_after: 25 Jun 2030" would be read as a crawler called "unavailable_after".
VALUED_DIRECTIVES = ("unavailable_after", "max-snippet", "max-image-preview", "max-video-preview")
OPEN_GRAPH_KEYS = ("og:title", "og:description", "og:image", "og:type", "og:url", "og:site_name")

_WS = re.compile(r"\s+")
_AGENT = re.compile(r"^[a-z0-9_-]+$")
_LINK_HEADER = re.compile(r"<([^>]+)>([^<]*)")
_REL_CANONICAL = re.compile(r"""rel\s*=\s*["']?[^"';]*\bcanonical\b""", re.IGNORECASE)
_DEFAULT_PORTS = {"http": 80, "https": 443}
_ESCAPE = re.compile(r"%([0-9A-Fa-f]{2})")
_UNRESERVED = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")
# What a path or a query may hold as it is; everything else gets percent-encoded.
_PATH_SAFE = "/:@!$&'()*+,;=%-._~"
_QUERY_SAFE = _PATH_SAFE + "?"


def _clean(text: str) -> str:
    return _WS.sub(" ", text.replace("\x00", "")).strip()


def _one_spelling(text: str, safe: str) -> str:
    """Percent-encoding written one way.

    Non-ASCII characters are encoded, hex digits are capitals, and characters that
    never needed encoding are written plainly (RFC 3986, 6.2.2). `%2F` stays as it
    is: an encoded slash is data, not a path separator.
    """
    def plain(match) -> str:
        char = chr(int(match.group(1), 16))
        return char if char in _UNRESERVED else match.group(0).upper()

    return _ESCAPE.sub(plain, quote(text, safe=safe))


def _host_letters(host: str) -> str:
    """A hostname in lower case with punycode labels turned back into the letters they
    stand for, so both ways of writing an internationalised name compare equal."""
    labels = []
    for label in host.lower().split("."):
        if label.startswith("xn--"):
            try:
                label = label[4:].encode("ascii").decode("punycode")
            except (UnicodeError, ValueError, IndexError):
                pass
        labels.append(label)
    return unicodedata.normalize("NFC", ".".join(labels))


def _join(base: str, href: str) -> str:
    """`href` resolved against `base`. A value that cannot be parsed stays as written:
    it is then reported as it is, instead of ending the measurement of the page."""
    try:
        return urljoin(base, href)
    except ValueError:
        return href


def _without_fragment(url: str) -> str:
    try:
        return urlunsplit(urlsplit(url)._replace(fragment=""))
    except ValueError:
        return url


def comparable(url: str) -> str:
    """A URL reduced to the parts that decide whether two URLs are the same page.

    Scheme and host are case-insensitive, a default port is noise, an empty path is
    the root, and a fragment never reaches the server. A non-ASCII path and its
    percent-encoded form are one page, as are an internationalised hostname and its
    punycode form: browsers and servers send the one for the other. Path case,
    trailing slashes below the root and the query string are left alone: servers
    may treat them as different pages, so calling them equal would hide real
    canonical mistakes.
    """
    try:
        parts = urlsplit(url.strip())
        port = parts.port
    except ValueError:
        return url.strip()
    scheme = parts.scheme.lower()
    host = _host_letters(parts.hostname or "")
    if ":" in host:
        host = f"[{host}]"
    if port is not None and port != _DEFAULT_PORTS.get(scheme):
        host = f"{host}:{port}"
    return urlunsplit((scheme, host, _one_spelling(parts.path or "/", _PATH_SAFE),
                       _one_spelling(parts.query, _QUERY_SAFE), ""))


class _Collector(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.html_lang: str | None = None
        self._seen_html = False
        self.titles: list[str] = []
        self._title: list[str] | None = None
        self._svg_depth = 0
        self.metas: list[tuple[str, str]] = []
        self.links: list[dict] = []
        self.h1s: list[str] = []
        self._h1: list[str] | None = None
        self.images = 0
        self.images_missing_alt = 0

    @staticmethod
    def _attrs(attrs) -> dict:
        out: dict = {}
        for key, value in attrs:
            out.setdefault(key.lower(), value or "")  # HTML: the first duplicate wins
        return out

    def _end_title(self) -> None:
        if self._title is not None:
            self.titles.append(_clean("".join(self._title)))
            self._title = None

    def _end_h1(self) -> None:
        if self._h1 is not None:
            self.h1s.append(_clean("".join(self._h1)))
            self._h1 = None

    def handle_starttag(self, tag, attrs):
        a = self._attrs(attrs)
        if tag == "svg":
            self._svg_depth += 1
        elif tag == "html" and not self._seen_html:
            self._seen_html = True
            self.html_lang = a.get("lang", "").strip() or None
        elif tag == "title":
            # <svg><title> is an accessible name for a drawing, not the page title.
            if self._svg_depth == 0 and self._title is None:
                self._title = []
        elif tag == "body":
            self._end_title()
        elif tag == "meta":
            key = (a.get("name") or a.get("property") or "").strip().lower()
            if key:
                self.metas.append((key, a.get("content", "")))
        elif tag == "link":
            self.links.append({"rel": a.get("rel", "").lower().split(),
                               "href": a.get("href", "").strip(),
                               "hreflang": a.get("hreflang", "").strip()})
        elif tag == "h1":
            self._end_h1()
            self._h1 = []
        elif tag == "img":
            self.images += 1
            if "alt" not in a:
                self.images_missing_alt += 1

    def handle_endtag(self, tag):
        if tag == "svg":
            self._svg_depth = max(0, self._svg_depth - 1)
        elif tag in ("title", "head"):
            self._end_title()
        elif tag == "h1":
            self._end_h1()

    def handle_data(self, data):
        if self._title is not None:
            self._title.append(data)
        if self._h1 is not None:
            self._h1.append(data)

    def finish(self) -> None:
        self._end_title()
        self._end_h1()


def _directives(value: str):
    """Yield (agent, directive) pairs from one robots meta content or X-Robots-Tag value.

    `agent` is None when the directive applies to every crawler.
    """
    agent = None
    for token in value.lower().split(","):
        token = token.strip()
        if not token:
            continue
        head, sep, tail = token.partition(":")
        head = head.strip()
        if sep and head not in VALUED_DIRECTIVES and _AGENT.match(head):
            agent = head
            token = tail.strip()
        yield agent, token.partition(":")[0].strip()


def _robots(metas, headers):
    robots_meta = [content for key, content in metas if key == "robots"]
    x_robots_tag = [value for name, value in headers if name.lower() == "x-robots-tag"]

    sources: list[str] = []
    noindex = nofollow = False

    def note(directive: str, source: str) -> None:
        nonlocal noindex, nofollow
        if directive in ("noindex", "none"):
            noindex = True
            if source not in sources:
                sources.append(source)
        if directive in ("nofollow", "none"):
            nofollow = True

    for key, content in metas:
        if key in ROBOTS_META_NAMES:
            for _, directive in _directives(content):
                note(directive, f"meta {key}")
    for value in x_robots_tag:
        for agent, directive in _directives(value):
            if agent is None:
                note(directive, "X-Robots-Tag")
            elif agent in MAJOR_AGENTS:
                note(directive, f"X-Robots-Tag ({agent})")
    return robots_meta, x_robots_tag, noindex, nofollow, sources


def _canonicals(links, headers, url: str) -> list[str]:
    found = [_join(url, link["href"]) for link in links
             if "canonical" in link["rel"] and link["href"]]
    for name, value in headers:
        if name.lower() != "link":
            continue
        for match in _LINK_HEADER.finditer(value):
            if _REL_CANONICAL.search(match.group(2)) and match.group(1).strip():
                found.append(_join(url, match.group(1).strip()))
    return [_without_fragment(u) for u in found]


def analyze(html: str, *, url: str, status: int, headers: list[tuple[str, str]],
            redirect_chain: list[str]) -> dict:
    """Measure one page. `url` is the address the HTML was finally served from."""
    col = _Collector()
    try:
        col.feed(html or "")
        col.close()
    except Exception:  # noqa: BLE001  html.parser is lenient; one odd page must not stop a batch
        pass
    col.finish()

    title = next((t for t in col.titles if t), None)
    descriptions = [_clean(content) for key, content in col.metas if key == "description"]
    description = next((d for d in descriptions if d), None)

    robots_meta, x_robots_tag, noindex, nofollow, sources = _robots(col.metas, headers)

    canonicals = _canonicals(col.links, headers, url)
    distinct = list(dict.fromkeys(comparable(u) for u in canonicals))
    if not distinct:
        canonical_status = "missing"
    elif len(distinct) > 1:
        canonical_status = "conflicting"
    else:
        canonical_status = "self" if distinct[0] == comparable(url) else "other"

    hreflang = [{"lang": link["hreflang"], "href": _join(url, link["href"])}
                for link in col.links
                if "alternate" in link["rel"] and link["hreflang"] and link["href"]]
    self_reference = (any(comparable(h["href"]) == comparable(url) for h in hreflang)
                      if hreflang else None)

    open_graph: dict = {}
    for key, content in col.metas:
        if key in OPEN_GRAPH_KEYS and key not in open_graph and _clean(content):
            open_graph[key] = _clean(content)

    return {
        "status": status,
        "final_url": url,
        "redirect_chain": list(redirect_chain),
        "redirect_count": len(redirect_chain),
        "https": urlsplit(url).scheme.lower() == "https",
        "title": title,
        "title_count": len(col.titles),
        "title_length": len(title) if title else 0,
        "meta_description": description,
        "meta_description_count": len(descriptions),
        "meta_description_length": len(description) if description else 0,
        "robots_meta": robots_meta,
        "x_robots_tag": x_robots_tag,
        "noindex": noindex,
        "nofollow": nofollow,
        "noindex_sources": sources,
        "canonicals": canonicals,
        "canonical": canonicals[0] if canonicals else None,
        "canonical_status": canonical_status,
        "h1": col.h1s,
        "h1_count": len(col.h1s),
        "html_lang": col.html_lang,
        "hreflang": hreflang,
        "hreflang_has_x_default": any(h["lang"].lower() == "x-default" for h in hreflang),
        "hreflang_self_reference": self_reference,
        "viewport": any(key == "viewport" for key, _ in col.metas),
        "open_graph": open_graph,
        "images": col.images,
        "images_missing_alt": col.images_missing_alt,
    }
