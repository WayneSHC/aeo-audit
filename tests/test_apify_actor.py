#!/usr/bin/env python3
"""Apify 技術稽核 Actor 的測試(僅用標準函式庫)。

Actor 把 aeo-technical-audit 的量測包成按次計費的服務,另外補上基本的頁面 SEO
檢查。這裡驗的是 Actor 自己的邏輯:輸入驗證、頁面 SEO 量測、sitemap 取頁、
量測結果對照成英文結論。量測本身由 tests/test_audit.py 守。

不打真實網站,也不需要 Apify 帳號或 SDK。
"""

from __future__ import annotations

import asyncio
import collections
import contextlib
import gzip
import hashlib
import http.client
import importlib
import importlib.util
import io
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import types
import zlib
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ACTOR = ROOT / "apify" / "technical-audit"
SRC = ACTOR / "src"


class Checker:
    def __init__(self) -> None:
        self.passed = 0
        self.failed: list[str] = []

    def eq(self, label: str, got, want) -> None:
        if got == want:
            self.passed += 1
        else:
            self.failed.append(f"{label}\n      得到 {got!r}\n      期望 {want!r}")

    def true(self, label: str, got) -> None:
        self.eq(label, bool(got), True)

    def false(self, label: str, got) -> None:
        self.eq(label, bool(got), False)

    def raises(self, label: str, fn, *args, **kwargs) -> None:
        """只認 ValueError:輸入有問題要用它回報,其他例外是程式錯誤。"""
        try:
            got = fn(*args, **kwargs)
        except ValueError:
            self.passed += 1
        except Exception as exc:  # noqa: BLE001
            self.failed.append(f"{label}\n      丟出的是 {type(exc).__name__}: {exc}")
        else:
            self.failed.append(f"{label}\n      沒有丟出 ValueError,回傳 {got!r}")

    def raises_as(self, label: str, exc_type, fn, *args, **kwargs):
        """預期丟出指定型別的例外,回傳該例外(沒丟出時回傳 None)。"""
        try:
            got = fn(*args, **kwargs)
        except exc_type as exc:
            self.passed += 1
            return exc
        except Exception as exc:  # noqa: BLE001
            self.failed.append(f"{label}\n      丟出的是 {type(exc).__name__}: {exc}")
        else:
            self.failed.append(f"{label}\n      沒有丟出 {exc_type.__name__},回傳 {got!r}")
        return None


def attempt(c: "Checker", label: str, fn, default=None):
    """跑一段可能丟例外的步驟。丟了就記成這一項失敗並回傳 default,後面的檢查照常進行。"""
    try:
        return fn()
    except Exception as exc:  # noqa: BLE001
        c.true(f"{label}(執行失敗 {type(exc).__name__}: {str(exc)[:160]})", False)
        return default


def load(name: str):
    if str(SRC) not in sys.path:
        sys.path.insert(0, str(SRC))
    return importlib.import_module(name)


# 各段測試產生的輸出列都記在這裡,最後一段拿它們對資料集的欄位定義。
SEEN_ROWS: list[dict] = []

_JSON_TYPES = {
    "string": lambda v: isinstance(v, str),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "null": lambda v: v is None,
    "array": lambda v: isinstance(v, list),
    "object": lambda v: isinstance(v, dict),
}


def schema_errors(value, schema: dict, path: str = "row") -> list[str]:
    """value 哪裡不符合 schema。只認資料集欄位定義用到的三個關鍵字:type、properties、items。

    Apify 會拿這份定義驗每一筆寫入的資料,不合就整筆拒收。型別寫錯一個,
    上架後每一列都寫不進去,所以用測試產生的列先驗過。
    """
    wanted = schema.get("type")
    kinds = [wanted] if isinstance(wanted, str) else list(wanted or [])
    if kinds and not any(_JSON_TYPES[k](value) for k in kinds):
        return [f"{path}: {type(value).__name__} 不在 {kinds}"]
    errors: list[str] = []
    if isinstance(value, dict):
        for key, sub in (schema.get("properties") or {}).items():
            if key in value:
                errors += schema_errors(value[key], sub, f"{path}.{key}")
    if isinstance(value, list) and isinstance(schema.get("items"), dict):
        for i, item in enumerate(value):
            errors += schema_errors(item, schema["items"], f"{path}[{i}]")
    return errors


# --------------------------------------------------------------------------
# 輸入驗證
# --------------------------------------------------------------------------

def check_input(c: Checker) -> None:
    m = load("actor_input")

    got = m.normalise_input({"urls": ["example.com"]})
    c.eq("沒寫協定時補 https", got["urls"], ["https://example.com"])
    c.eq("預設值", (got["max_pages_per_site"], got["check_ai_crawlers"],
                    got["probe_confirmations"], got["render_check"], got["timeout_secs"]),
         (1, True, 3, True, 25))

    c.eq("去掉 fragment", m.normalise_url("https://a.com/x#frag"), "https://a.com/x")
    c.eq("保留路徑與查詢字串", m.normalise_url("https://a.com/x?y=1&z=2"),
         "https://a.com/x?y=1&z=2")
    c.eq("主機名稱轉小寫、去掉前後空白", m.normalise_url("  HTTPS://Example.COM/Path "),
         "https://example.com/Path")
    c.eq("保留連接埠", m.normalise_url("http://a.com:8080/"), "http://a.com:8080/")
    c.eq("重複的網址只留一個",
         m.normalise_input({"urls": ["a.com", "https://a.com", "b.com"]})["urls"],
         ["https://a.com", "https://b.com"])
    c.eq("接受 {url: ...} 形式的項目",
         m.normalise_input({"urls": [{"url": "a.com"}]})["urls"], ["https://a.com"])

    for bad in ["ftp://a.com", "localhost", "http://127.0.0.1", "http://10.0.0.5",
                "http://169.254.169.254", "http://[::1]", "foo.internal", "printer.local",
                "http://192.168.1.1/admin", "http://[::ffff:127.0.0.1]/", "intranet",
                "http://0x7f.0.0.1/", "http://2130706433/", "http://user:pw@a.com/",
                "", "   ", "https://", "javascript:alert(1)"]:
        c.raises(f"拒絕 {bad!r}", m.normalise_url, bad)
    c.raises("網址不是字串", m.normalise_url, 123)

    # 檢查要做在「實際送出去的主機名稱」上。字面上繞得過去的寫法,解析器會把它
    # 讀回內部位址:結尾多一個點、全形字元、表意文字句號、百分比編碼。
    for bad in ["foo.internal.", "localhost.", "printer.local.", "http://127.0.0.1./",
                "a.b。internal", "foo.ｉｎｔｅｒｎａｌ",
                "ｌｏｃａｌｈｏｓｔ",
                "http://１２７.０.０.１/",
                "http://１０．０．０．５/",
                "https://%6c%6fcalhost.example/", "https://exa mple.com/", "a..com",
                "https://-bad-.example.com/", "x" * 64 + ".com",
                ".".join(["a" * 60] * 5) + ".com", "http://127.1/", "http://0177.0.0.1/"]:
        c.raises(f"拒絕 {bad!r}", m.normalise_url, bad)
    c.eq("國際化網域轉成送出去的 ASCII 形式",
         m.normalise_url("https://bücher.example/"), "https://xn--bcher-kva.example/")
    c.eq("結尾的點去掉", m.normalise_url("https://Example.com./x"), "https://example.com/x")
    c.eq("含底線與連字號的子網域可用",
         m.normalise_url("https://my_shop-1.example.co.uk/"), "https://my_shop-1.example.co.uk/")
    c.raises("放行本機位址時仍拒絕不合法的主機名稱",
             m.normalise_url, "http://exa mple.test/", allow_private=True)
    c.eq("放行本機位址時單一標籤的主機名稱可用",
         m.normalise_url("http://localhost:8000/", allow_private=True), "http://localhost:8000/")

    c.eq("測試時可放行本機位址",
         m.normalise_url("http://127.0.0.1:8000/", allow_private=True),
         "http://127.0.0.1:8000/")
    c.raises("放行本機位址時仍拒絕非 http 協定",
             m.normalise_url, "file:///etc/passwd", allow_private=True)
    c.eq("公開 IP 位址可用", m.normalise_url("http://93.184.216.34/"),
         "http://93.184.216.34/")

    c.raises("輸入不是物件", m.normalise_input, ["a.com"])
    c.raises("沒有 urls", m.normalise_input, {})
    c.raises("urls 是空陣列", m.normalise_input, {"urls": []})
    c.raises("urls 是字串", m.normalise_input, {"urls": "a.com"})
    c.raises("urls 超過上限", m.normalise_input,
             {"urls": [f"site{i}.com" for i in range(m.MAX_URLS + 1)]})
    c.eq("urls 剛好在上限",
         len(m.normalise_input({"urls": [f"site{i}.com" for i in range(m.MAX_URLS)]})["urls"]),
         m.MAX_URLS)

    for name, (low, high, default) in m.LIMITS.items():
        for bad in [low - 1, high + 1, True, str(default), 1.5, None]:
            c.raises(f"{name} 拒絕 {bad!r}", m.normalise_input, {"urls": ["a.com"], name: bad})
    c.eq("整數欄位的範圍", m.LIMITS,
         {"maxPagesPerSite": (1, 50, 1), "probeConfirmations": (1, 5, 3),
          "timeoutSecs": (5, 60, 25)})
    got = m.normalise_input({"urls": ["a.com"], "maxPagesPerSite": 50,
                             "probeConfirmations": 1, "timeoutSecs": 60,
                             "checkAiCrawlers": False, "renderCheck": False})
    c.eq("接受範圍內的值", (got["max_pages_per_site"], got["probe_confirmations"],
                            got["timeout_secs"], got["check_ai_crawlers"], got["render_check"]),
         (50, 1, 60, False, False))
    c.raises("布林欄位拒絕字串", m.normalise_input, {"urls": ["a.com"], "renderCheck": "yes"})
    c.raises("布林欄位拒絕數字", m.normalise_input, {"urls": ["a.com"], "checkAiCrawlers": 1})

    try:
        m.normalise_input({"urls": ["a.com"], "maxPagesPerSite": 99})
    except ValueError as exc:
        c.true("錯誤訊息點名欄位", "maxPagesPerSite" in str(exc))
        c.false("錯誤訊息是英文", any(ord(ch) > 0x2E7F for ch in str(exc)))


# --------------------------------------------------------------------------
# 頁面 SEO 量測
# --------------------------------------------------------------------------

FULL_PAGE = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>Blue Widgets</title>
  <meta name="description" content="Hand-made blue widgets, shipped worldwide.">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="robots" content="index, follow">
  <link rel="canonical" href="https://shop.example/widgets/blue">
  <link rel="alternate" hreflang="en" href="https://shop.example/widgets/blue">
  <link rel="alternate" hreflang="de" href="https://shop.example/de/widgets/blau">
  <link rel="alternate" hreflang="x-default" href="https://shop.example/widgets/blue">
  <meta property="og:title" content="Blue Widgets">
  <meta property="og:image" content="https://shop.example/blue.png">
</head>
<body>
  <svg><title>icon</title></svg>
  <h1>Blue <em>Widgets</em>
     for sale</h1>
  <img src="a.png" alt="A blue widget">
  <img src="spacer.gif" alt="">
  <img src="b.png">
</body>
</html>"""

PAGE_URL = "https://shop.example/widgets/blue"


def analyze(m, html, url=PAGE_URL, status=200, headers=(), redirect_chain=()):
    return m.analyze(html, url=url, status=status, headers=list(headers),
                     redirect_chain=list(redirect_chain))


def page(head: str = "", body: str = "", lang: str = ' lang="en"') -> str:
    return f"<!doctype html><html{lang}><head>{head}</head><body>{body}</body></html>"


def check_onpage(c: Checker) -> None:
    m = load("onpage")

    f = analyze(m, FULL_PAGE)
    c.eq("標題", f["title"], "Blue Widgets")
    c.eq("標題長度", f["title_length"], 12)
    c.eq("svg 裡的 <title> 不算頁面標題", f["title_count"], 1)
    c.eq("meta description", f["meta_description"], "Hand-made blue widgets, shipped worldwide.")
    c.eq("meta description 長度", f["meta_description_length"], 42)
    c.eq("meta description 數量", f["meta_description_count"], 1)
    c.eq("canonical 指向自己", f["canonical_status"], "self")
    c.eq("canonical 網址", f["canonical"], PAGE_URL)
    c.eq("h1 內的行內標籤與換行攤平", f["h1"], ["Blue Widgets for sale"])
    c.eq("h1 數量", f["h1_count"], 1)
    c.eq("html lang", f["html_lang"], "en")
    c.eq("有 viewport", f["viewport"], True)
    c.eq("index, follow 不是 noindex", (f["noindex"], f["nofollow"]), (False, False))
    c.eq("hreflang 數量", len(f["hreflang"]), 3)
    c.eq("hreflang 有 x-default", f["hreflang_has_x_default"], True)
    c.eq("hreflang 有自我參照", f["hreflang_self_reference"], True)
    c.eq("Open Graph", f["open_graph"],
         {"og:title": "Blue Widgets", "og:image": "https://shop.example/blue.png"})
    c.eq("圖片數", f["images"], 3)
    c.eq("alt=\"\" 是合法的裝飾圖,只有完全沒寫 alt 才算缺", f["images_missing_alt"], 1)
    c.eq("狀態碼與最終網址", (f["status"], f["final_url"]), (200, PAGE_URL))
    c.eq("沒有轉址", f["redirect_count"], 0)
    c.eq("https", f["https"], True)

    # --- canonical ---
    def canon(head, url=PAGE_URL, headers=()):
        return analyze(m, page(head), url=url, headers=headers)

    c.eq("沒有 canonical", canon("")["canonical_status"], "missing")
    c.eq("沒有 canonical 時值為 None", canon("")["canonical"], None)
    r = canon('<link rel="canonical" href="/widgets/blue">')
    c.eq("相對 canonical 以頁面網址解析", (r["canonical"], r["canonical_status"]),
         (PAGE_URL, "self"))
    c.eq("根路徑有沒有斜線視為相同",
         canon('<link rel="canonical" href="https://a.com">', url="https://a.com/")["canonical_status"],
         "self")
    c.eq("主機名稱大小寫不影響",
         canon('<link rel="canonical" href="https://SHOP.example/widgets/blue">')["canonical_status"],
         "self")
    c.eq("指向別頁", canon('<link rel="canonical" href="https://shop.example/widgets">')
         ["canonical_status"], "other")
    c.eq("查詢字串不同就是別頁",
         canon('<link rel="canonical" href="/widgets/blue">',
               url=PAGE_URL + "?color=navy")["canonical_status"], "other")
    c.eq("兩個不同的 canonical 互相衝突",
         canon('<link rel="canonical" href="/a"><link rel="canonical" href="/b">')
         ["canonical_status"], "conflicting")
    c.eq("兩個相同的 canonical 不算衝突",
         canon('<link rel="canonical" href="/widgets/blue">'
               '<link rel="canonical" href="https://shop.example/widgets/blue">')
         ["canonical_status"], "self")
    c.eq("rel 有多個值也認得",
         canon('<link rel="Canonical nofollow" href="/widgets/blue">')["canonical_status"], "self")
    c.eq("Link 標頭的 canonical",
         canon("", headers=[("Link", '<https://shop.example/other>; rel="canonical"')])
         ["canonical_status"], "other")
    c.eq("空的 href 不算", canon('<link rel="canonical" href="">')["canonical_status"], "missing")

    # --- noindex ---
    def robots(head="", headers=()):
        r = analyze(m, page(head), headers=headers)
        return r["noindex"], r["nofollow"]

    c.eq("meta robots noindex(大小寫不拘)",
         robots('<meta name="robots" content="NOINDEX, follow">'), (True, False))
    c.eq("content=none 等於 noindex 加 nofollow",
         robots('<meta name="ROBOTS" content="none">'), (True, True))
    c.eq("meta googlebot noindex",
         robots('<meta name="googlebot" content="noindex">'), (True, False))
    c.eq("X-Robots-Tag 標頭", robots(headers=[("X-Robots-Tag", "noindex, nofollow")]),
         (True, True))
    c.eq("X-Robots-Tag 指定 googlebot", robots(headers=[("x-robots-tag", "googlebot: noindex")]),
         (True, False))
    c.eq("只針對冷門 bot 的 X-Robots-Tag 不算整頁 noindex",
         robots(headers=[("X-Robots-Tag", "otherbot: noindex")]), (False, False))
    c.eq("unavailable_after 不是 bot 名稱",
         robots(headers=[("X-Robots-Tag", "unavailable_after: 25 Jun 2030 15:00:00 PST")]),
         (False, False))
    c.eq("max-snippet 不是 noindex", robots('<meta name="robots" content="max-snippet:-1">'),
         (False, False))
    r = analyze(m, page('<meta name="robots" content="noindex">'),
                headers=[("X-Robots-Tag", "googlebot: noindex")])
    c.eq("noindex 的來源都列出來", r["noindex_sources"],
         ["meta robots", "X-Robots-Tag (googlebot)"])
    c.eq("原始值保留", (r["robots_meta"], r["x_robots_tag"]),
         (["noindex"], ["googlebot: noindex"]))

    # --- 缺漏與重複 ---
    bare = analyze(m, page("", "<p>Hello</p>", lang=""))
    c.eq("沒有標題", (bare["title"], bare["title_count"], bare["title_length"]), (None, 0, 0))
    c.eq("沒有 description",
         (bare["meta_description"], bare["meta_description_count"]), (None, 0))
    c.eq("沒有 h1", (bare["h1"], bare["h1_count"]), ([], 0))
    c.eq("沒有 lang", bare["html_lang"], None)
    c.eq("沒有 viewport", bare["viewport"], False)
    c.eq("沒有 hreflang 時自我參照不適用", bare["hreflang_self_reference"], None)
    c.eq("沒有 hreflang", (bare["hreflang"], bare["hreflang_has_x_default"]), ([], False))
    c.eq("沒有 Open Graph", bare["open_graph"], {})

    dup = analyze(m, page("<title>One</title><title>Two</title>"
                          '<meta name="description" content="a"><meta name="description" content="b">',
                          "<h1>First</h1><h1>Second</h1>"))
    c.eq("兩個標題取第一個", (dup["title"], dup["title_count"]), ("One", 2))
    c.eq("兩個 description", dup["meta_description_count"], 2)
    c.eq("兩個 h1", (dup["h1"], dup["h1_count"]), (["First", "Second"], 2))
    c.eq("空白的標題視為沒有",
         analyze(m, page("<title>   </title>"))["title"], None)
    c.eq("標題裡的實體與多餘空白",
         analyze(m, page("<title> Tom &amp; Jerry\n  &#8212; Shop </title>"))["title"],
         "Tom & Jerry — Shop")
    c.eq("空的 h1 仍算一個", analyze(m, page("", "<h1></h1>"))["h1_count"], 1)

    # --- hreflang ---
    hl = analyze(m, page('<link rel="alternate" hreflang="de" href="https://shop.example/de/">'
                         '<link rel="alternate" hreflang="fr" href="https://shop.example/fr/">'))
    c.eq("hreflang 缺自我參照", hl["hreflang_self_reference"], False)
    c.eq("hreflang 沒有 x-default", hl["hreflang_has_x_default"], False)
    c.eq("hreflang 內容", hl["hreflang"][0],
         {"lang": "de", "href": "https://shop.example/de/"})
    c.eq("沒有 hreflang 屬性的 alternate(如 RSS)不算",
         analyze(m, page('<link rel="alternate" type="application/rss+xml" href="/feed">'))
         ["hreflang"], [])

    # --- 轉址與協定 ---
    red = analyze(m, page(), url="https://www.a.com/",
                  redirect_chain=["http://a.com/", "https://a.com/"])
    c.eq("轉址次數", red["redirect_count"], 2)
    c.eq("轉址鏈保留", red["redirect_chain"], ["http://a.com/", "https://a.com/"])
    c.eq("非 https", analyze(m, page(), url="http://a.com/")["https"], False)
    c.eq("狀態碼照實記錄", analyze(m, page(), status=404)["status"], 404)

    # --- 壞掉或奇怪的 HTML 不能讓整批中斷 ---
    for label, html in [("空字串", ""), ("純文字", "just some text"),
                        ("沒關的標題", "<html><head><title>Never closed"),
                        ("沒關的 h1", "<h1>Open <p>para"),
                        ("亂碼標籤", "<<<>>> <meta <link rel= <h1"),
                        ("NUL 字元", "<title>a\x00b</title>")]:
        try:
            r = analyze(m, html)
            c.true(f"{label}:回傳完整的鍵", {"title", "canonical_status", "h1_count",
                                              "noindex", "images"} <= set(r))
        except Exception as exc:  # noqa: BLE001
            c.true(f"{label}:丟出 {type(exc).__name__}: {exc}", False)
    c.eq("沒關的標題仍讀得到", analyze(m, "<html><head><title>Never closed")["title"],
         "Never closed")
    huge = analyze(m, page("<title>" + "x" * 5000 + "</title>"))
    c.eq("超長標題照實量長度", huge["title_length"], 5000)
    c.eq("script 裡的字串不會被當成標籤",
         analyze(m, page('<script>var s = "<h1>fake</h1><title>fake</title>";</script>'
                         "<title>Real</title>", "<h1>Real</h1>"))["h1"], ["Real"])


# --------------------------------------------------------------------------
# sitemap 取頁
# --------------------------------------------------------------------------

def urlset(*locs: str) -> bytes:
    body = "".join(f"<url><loc>{u}</loc><lastmod>2026-01-01</lastmod></url>" for u in locs)
    return (f'<?xml version="1.0" encoding="UTF-8"?>'
            f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{body}</urlset>').encode()


def sitemap_index(*locs: str) -> bytes:
    body = "".join(f"<sitemap><loc>{u}</loc></sitemap>" for u in locs)
    return (f'<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{body}'
            f"</sitemapindex>").encode()


class FakeFetch:
    """記下被抓過的網址,用來驗證「不該抓的沒有抓」。"""

    def __init__(self, routes: dict) -> None:
        self.routes = routes
        self.calls: list[str] = []

    def __call__(self, url: str):
        self.calls.append(url)
        return self.routes.get(url, (404, b"not found"))


def check_sitemap(c: Checker) -> None:
    import gzip

    m = load("sitemap")
    origin = "https://a.com"

    # --- robots.txt 裡的 Sitemap 行 ---
    robots = ("User-agent: *\nDisallow: /private\n"
              "Sitemap: https://a.com/sitemap.xml\n"
              "  sitemap:https://a.com/news.xml  \n"
              "# Sitemap: https://a.com/commented.xml\n"
              "Sitemap: ftp://a.com/x.xml\nSitemap:\n")
    c.eq("讀出 Sitemap 行(大小寫不拘、略過註解與非 http)",
         m.sitemaps_from_robots(robots),
         ["https://a.com/sitemap.xml", "https://a.com/news.xml"])
    c.eq("沒有 robots.txt", m.sitemaps_from_robots(None), [])
    c.eq("robots.txt 沒寫 Sitemap", m.sitemaps_from_robots("User-agent: *\nAllow: /\n"), [])

    # --- 解析 ---
    kind, locs = m.parse_sitemap(urlset("https://a.com/1", "https://a.com/2?x=1&amp;y=2",
                                        " https://a.com/3\n").decode())
    c.eq("urlset", kind, "urlset")
    c.eq("loc 反跳脫並去掉空白", locs,
         ["https://a.com/1", "https://a.com/2?x=1&y=2", "https://a.com/3"])
    c.eq("sitemap index", m.parse_sitemap(sitemap_index("https://a.com/s1.xml").decode()),
         ("index", ["https://a.com/s1.xml"]))
    c.eq("CDATA 包住的 loc",
         m.parse_sitemap("<urlset><url><loc><![CDATA[https://a.com/c?a=1&b=2]]></loc></url></urlset>"),
         ("urlset", ["https://a.com/c?a=1&b=2"]))
    c.eq("圖片 sitemap 的 image:loc 不是頁面",
         m.parse_sitemap("<urlset><url><loc>https://a.com/p</loc>"
                         "<image:image><image:loc>https://a.com/p.png</image:loc></image:image>"
                         "</url></urlset>"), ("urlset", ["https://a.com/p"]))
    c.eq("不是 sitemap 的內容", m.parse_sitemap("<html><body>404</body></html>"), ("unknown", []))
    c.eq("空字串", m.parse_sitemap(""), ("unknown", []))

    # --- 解壓縮與大小上限 ---
    c.eq("一般內容照原樣解碼", m.decode_body(b"<urlset></urlset>"), "<urlset></urlset>")
    c.eq("gzip 內容可解", m.decode_body(gzip.compress(urlset("https://a.com/z"))),
         urlset("https://a.com/z").decode())
    bomb = gzip.compress(b"\x00" * 12_000_000)
    c.true("測試用的壓縮炸彈夠小", len(bomb) < 100_000)
    c.true("解壓不超過預設上限", len(m.decode_body(bomb)) <= m.MAX_BYTES)
    c.eq("解壓遵守指定的上限", len(m.decode_body(bomb, limit=1000)), 1000)
    c.eq("未壓縮的內容也遵守上限", len(m.decode_body(b"x" * 5000, limit=1000)), 1000)
    c.eq("壞掉的 gzip 不丟例外", m.decode_body(b"\x1f\x8b\x08garbage"), "")
    c.eq("非 UTF-8 的位元組不丟例外", "a" in m.decode_body(b"a\xff\xfeb"), True)
    c.eq("上限常數", (m.MAX_BYTES, m.MAX_CHILD_SITEMAPS), (5_000_000, 3))

    # --- 探索:robots.txt 有寫 ---
    f = FakeFetch({"https://a.com/sitemap.xml": (200, urlset(
        "https://a.com/", "https://a.com/about", "https://other.com/x",
        "https://a.com/about", "https://A.com/contact", "mailto:x@a.com", "/relative"))})
    r = m.discover_pages(f, origin, "Sitemap: https://a.com/sitemap.xml\n", limit=2)
    c.eq("用 robots.txt 指的 sitemap", (r["sitemap_url"], r["source"], r["status"]),
         ("https://a.com/sitemap.xml", "robots.txt", 200))
    c.eq("只回 limit 個", r["pages"], ["https://a.com/", "https://a.com/about"])
    c.eq("url_count 是同主機、去重複後的總數", r["url_count"], 3)
    c.eq("robots.txt 有寫時不去猜預設位置", f.calls, ["https://a.com/sitemap.xml"])

    # --- 探索:robots.txt 沒寫,改試預設位置 ---
    f = FakeFetch({"https://a.com/sitemap.xml": (200, urlset("https://a.com/p1"))})
    r = m.discover_pages(f, origin, None, limit=10)
    c.eq("預設位置", (r["sitemap_url"], r["source"], r["pages"]),
         ("https://a.com/sitemap.xml", "default", ["https://a.com/p1"]))
    f = FakeFetch({})
    r = m.discover_pages(f, origin, "User-agent: *\n", limit=10)
    c.eq("找不到 sitemap", (r["sitemap_url"], r["source"], r["status"], r["url_count"], r["pages"]),
         (None, "default", 404, 0, []))
    r = m.discover_pages(lambda url: (None, b""), origin, None, limit=10)
    c.eq("連線失敗不丟例外", (r["sitemap_url"], r["status"], r["pages"]), (None, None, []))
    r = m.discover_pages(FakeFetch({"https://a.com/sitemap.xml": (200, b"<html>soft 404</html>")}),
                         origin, None, limit=10)
    c.eq("回 200 但不是 sitemap 視為找不到", (r["sitemap_url"], r["pages"]), (None, []))

    # --- 探索:sitemap index ---
    children = [f"https://a.com/s{i}.xml" for i in range(1, 5)]
    routes = {"https://a.com/sitemap.xml": (200, sitemap_index(*children))}
    for i, child in enumerate(children, 1):
        routes[child] = (200, urlset(f"https://a.com/c{i}a", f"https://a.com/c{i}b"))
    f = FakeFetch(routes)
    r = m.discover_pages(f, origin, None, limit=50)
    c.eq("index 只抓前 3 個子 sitemap,依序",
         f.calls, ["https://a.com/sitemap.xml"] + children[:3])
    c.eq("子 sitemap 的頁面依序合併", r["pages"],
         ["https://a.com/c1a", "https://a.com/c1b", "https://a.com/c2a",
          "https://a.com/c2b", "https://a.com/c3a", "https://a.com/c3b"])
    f = FakeFetch(routes)
    r = m.discover_pages(f, origin, None, limit=2)
    c.eq("已經夠了就不再抓下一個子 sitemap", f.calls, ["https://a.com/sitemap.xml", children[0]])
    c.eq("夠了就停", r["pages"], ["https://a.com/c1a", "https://a.com/c1b"])
    routes2 = dict(routes)
    routes2[children[0]] = (200, sitemap_index("https://a.com/deep.xml"))
    f = FakeFetch(routes2)
    r = m.discover_pages(f, origin, None, limit=50)
    c.false("子 sitemap 又是 index 時不再往下追", "https://a.com/deep.xml" in f.calls)
    c.eq("略過壞掉的子 sitemap,其餘照用", r["pages"],
         ["https://a.com/c2a", "https://a.com/c2b", "https://a.com/c3a", "https://a.com/c3b"])

    # --- 探索:robots.txt 列了多個,第一個壞了用第二個 ---
    f = FakeFetch({"https://a.com/b.xml": (200, urlset("https://a.com/from-b"))})
    r = m.discover_pages(f, origin, "Sitemap: https://a.com/a.xml\nSitemap: https://a.com/b.xml\n",
                         limit=5)
    c.eq("第一個壞了改用第二個", (r["sitemap_url"], r["pages"]),
         ("https://a.com/b.xml", ["https://a.com/from-b"]))
    many = "".join(f"Sitemap: https://a.com/m{i}.xml\n" for i in range(10))
    f = FakeFetch({})
    m.discover_pages(f, origin, many, limit=5)
    c.eq("最多試 3 個候選", len(f.calls), 3)

    # --- limit 為 0(只查單頁)時仍回報找不找得到 sitemap,但不列頁面 ---
    f = FakeFetch({"https://a.com/sitemap.xml": (200, urlset("https://a.com/p1"))})
    r = m.discover_pages(f, origin, None, limit=0)
    c.eq("limit 0 不列頁面", (r["sitemap_url"], r["pages"], r["url_count"]),
         ("https://a.com/sitemap.xml", [], 1))


# --------------------------------------------------------------------------
# 量測結果 → 英文結論
# --------------------------------------------------------------------------

def make_bot(ua, purpose="retrieval", impact="high", allowed=True, code="ok", **extra):
    """照 audit.py 的輸出形狀造一筆 bot。reason 故意留中文,用來驗證它不會漏進英文結論。"""
    live = {"status": 200, "bytes": 9000, "blocked": False, "reason": "ok",
            "reason_code": "ok", "samples": 3, "blocked_samples": 0, "consistent": True}
    if code in ("http_block", "challenge_page", "differential_status", "differential_size",
                "network_error"):
        live.update(status=403, blocked=True, blocked_samples=3,
                    reason="差別待遇:瀏覽器 UA 得 200,此 bot 得 403", reason_code=code)
    elif code == "intermittent":
        live.update(blocked=None, blocked_samples=1, consistent=False,
                    reason="間歇性阻擋:3 次中 1 次被擋", reason_code=code)
    elif code == "server_error":
        live.update(status=503, blocked=None, reason="server-error(無法判定,建議重測)",
                    reason_code=code)
    elif code in ("skipped", "declared_disallowed"):
        live = {"status": None, "blocked": None, "reason": code, "reason_code": code}
    return {"ua": ua, "vendor": "Vendor", "purpose": purpose, "impact": impact,
            "note": "中文說明", "declared_allowed": allowed, "basis": "robots.txt",
            "live": live, **extra}


def make_raw(bots=None, **over):
    raw = {
        "tool": "aeo-technical-audit", "schema_version": 1,
        "audited_at": "2026-12-14T10:00:00+08:00",
        "target": {"url": PAGE_URL, "origin": "https://shop.example",
                   "final_status": 200, "html_bytes": 9000},
        "bot_list_reviewed": "2026-12-05",
        "robots_txt": {"url": "https://shop.example/robots.txt", "status": 200, "error": None},
        "robots_txt_present": True,
        "bots": bots if bots is not None else [
            make_bot("OAI-SearchBot"), make_bot("PerplexityBot"),
            make_bot("DuckAssistBot", impact="low"),
            make_bot("GPTBot", purpose="training", impact="none")],
        "probe_confirmations": 3,
        "static_content": {"main_chars": 3200, "sentence_count": 40, "state": "ok",
                           "note": "靜態主內容 3200 個字元,爬蟲讀得到。",
                           "likely_js_shell": False, "js_app_signals": [], "script_count": 2,
                           "thresholds": {"empty": 200, "thin": 500}},
        "structured_data": {"entity_count": 2, "types": ["Organization", "Product"],
                            "has_organization": True, "has_faqpage": False,
                            "organization_has_id": True, "same_as": ["https://x.example/shop"],
                            "same_as_count": 1, "faq_answers_not_in_visible_text": [],
                            "parse_errors": []},
        "render_gap": {"measured": True, "static_main_chars": 3200, "rendered_main_chars": 3300,
                       "static_to_rendered_ratio": 0.9697, "rendered_sentence_count": 40,
                       "sentences_missing_from_static": 1, "sentence_coverage": 0.975,
                       "missing_samples": ["Only after JavaScript."]},
        "core_web_vitals": {"available": False, "reason": "未設定 CRUX_API_KEY,已跳過。"},
    }
    for key, value in over.items():
        if isinstance(value, dict) and isinstance(raw.get(key), dict):
            raw[key] = {**raw[key], **value}
        else:
            raw[key] = value
    return raw


SITEMAP_OK = {"sitemap_url": "https://shop.example/sitemap.xml", "source": "robots.txt",
              "status": 200, "url_count": 120, "pages": []}
CJK_RE = __import__("re").compile("[⺀-鿿豈-﫿＀-￯]")
FORBIDDEN = ("guarantee", "compliant", "compliance", "certified", "ranking boost")


def check_findings(c: Checker) -> None:
    import json

    m = load("findings")
    onpage = load("onpage")
    healthy_facts = analyze(onpage, FULL_PAGE)

    def row(raw=None, facts="default", sitemap_info=SITEMAP_OK, entry=True, render=True, ai=True):
        built = m.build_row(PAGE_URL, raw if raw is not None else make_raw(),
                            healthy_facts if facts == "default" else facts, sitemap_info,
                            is_site_entry=entry, render_requested=render, ai_check_requested=ai)
        SEEN_ROWS.append(built)
        return built

    def sev(r, check):
        hits = [f for f in r["findings"] if f["check"] == check]
        return hits[0]["severity"] if len(hits) == 1 else f"{len(hits)} 筆"

    def find(r, check):
        return next(f for f in r["findings"] if f["check"] == check)

    def facts_for(html, **kw):
        return analyze(onpage, html, **kw)

    # --- 健康的頁面 ---
    r = row()
    c.eq("健康頁面沒有 issue", r["issueCount"], 0)
    c.eq("健康頁面沒有 warning", r["warningCount"], 0)
    c.eq("每個檢查代號各出現一次", sorted(f["check"] for f in r["findings"]),
         sorted(m.PAGE_CHECKS + m.SITE_CHECKS))
    c.eq("每筆結論的欄位", {tuple(sorted(f)) for f in r["findings"]},
         {("check", "evidence", "message", "severity")})
    c.true("嚴重度只有五種", {f["severity"] for f in r["findings"]} <= set(m.SEVERITIES))
    c.eq("嚴重度的值", m.SEVERITIES, ("issue", "warning", "info", "not_measured", "pass"))
    c.eq("攤平欄位", (r["url"], r["finalUrl"], r["httpStatus"], r["indexable"], r["title"],
                      r["titleLength"], r["canonicalStatus"], r["h1Count"], r["htmlLang"],
                      r["mainContentChars"], r["staticContentState"], r["likelyJsShell"],
                      r["sentenceCoverage"], r["jsonLdTypes"], r["isSiteEntry"], r["error"]),
         (PAGE_URL, PAGE_URL, 200, True, "Blue Widgets", 12, "self", 1, "en",
          3200, "ok", False, 0.975, ["Organization", "Product"], True, None))
    c.eq("實測沒被擋時是空陣列,不是 None", r["aiBotsBlocked"], [])
    c.eq("稽核時間照抄", r["auditedAt"], "2026-12-14T10:00:00+08:00")
    c.eq("可以序列化成 JSON", json.loads(json.dumps(r))["title"], "Blue Widgets")
    c.eq("沒有綜合分數", [k for k in r if "score" in k.lower()], [])

    # --- 收錄 ---
    noindex = facts_for(page('<title>T</title><meta name="robots" content="noindex">'))
    r = row(facts=noindex)
    c.eq("noindex 是 issue", sev(r, "indexing.robots_meta"), "issue")
    c.eq("noindex 的頁面不可收錄", r["indexable"], False)
    c.true("說明 noindex 來自哪裡", "meta robots" in find(r, "indexing.robots_meta")["message"])
    for label, head, want in [
            ("canonical 指向別頁", '<link rel="canonical" href="/other">', "issue"),
            ("canonical 互相衝突",
             '<link rel="canonical" href="/a"><link rel="canonical" href="/b">', "issue"),
            ("沒有 canonical", "", "warning")]:
        c.eq(label, sev(row(facts=facts_for(page("<title>T</title>" + head))),
                        "indexing.canonical"), want)

    # --- 頁面標籤 ---
    bare = row(facts=facts_for(page("", "<p>x</p>", lang="")))
    c.eq("沒有標題是 issue", sev(bare, "onpage.title"), "issue")
    for check in ("onpage.meta_description", "onpage.h1", "onpage.lang", "onpage.viewport"):
        c.eq(f"缺 {check} 是 warning", sev(bare, check), "warning")
    c.eq("沒有 hreflang 只是資訊", sev(bare, "onpage.hreflang"), "info")
    dup = row(facts=facts_for(page("<title>A</title><title>B</title>", "<h1>a</h1><h1>b</h1>")))
    c.eq("兩個標題是 warning", sev(dup, "onpage.title"), "warning")
    c.eq("兩個 h1 是 warning", sev(dup, "onpage.h1"), "warning")
    c.eq("hreflang 缺自我參照是 warning",
         sev(row(facts=facts_for(page(
             '<title>T</title><link rel="alternate" hreflang="de" href="/de/">'))),
             "onpage.hreflang"), "warning")
    c.eq("長度只報數字,不下判斷", sev(row(facts=facts_for(page(
        "<title>" + "x" * 300 + "</title>"))), "onpage.title"), "pass")
    c.eq("Open Graph 與圖片 alt 只是資訊",
         (sev(row(), "onpage.open_graph"), sev(row(), "onpage.images_alt")), ("info", "info"))

    # --- 轉址 ---
    one = facts_for(FULL_PAGE, redirect_chain=["http://shop.example/widgets/blue"])
    two = facts_for(FULL_PAGE, redirect_chain=["http://a.example/", "https://a.example/"])
    c.eq("一次轉址只是資訊", sev(row(facts=one), "http.status"), "info")
    c.eq("連續轉址是 warning", sev(row(facts=two), "http.status"), "warning")
    c.eq("轉址次數攤平", row(facts=two)["redirectCount"], 2)
    c.eq("非 200 是 issue", sev(row(facts=facts_for(FULL_PAGE, status=206)), "http.status"),
         "issue")

    # --- 靜態主內容 ---
    shell = make_raw(static_content={"main_chars": 0, "state": "empty", "likely_js_shell": True,
                                     "js_app_signals": ["empty-mount:#root"], "script_count": 3})
    r = row(shell)
    c.eq("JavaScript 空殼是 issue", sev(r, "content.static_main"), "issue")
    c.true("說明原因是 JavaScript", "JavaScript" in find(r, "content.static_main")["message"])
    short = make_raw(static_content={"main_chars": 156, "state": "empty",
                                     "likely_js_shell": False, "script_count": 0})
    r = row(short)
    c.eq("本來就短的靜態頁不是 issue", sev(r, "content.static_main"), "warning")
    c.false("短頁面不建議改用伺服器端渲染",
            "rendering" in find(r, "content.static_main")["message"].lower())
    c.eq("內容偏少是 warning",
         sev(row(make_raw(static_content={"main_chars": 350, "state": "thin"})),
             "content.static_main"), "warning")

    # --- 渲染落差 ---
    for coverage, want in [(0.4, "issue"), (0.49, "issue"), (0.5, "warning"), (0.8, "warning"),
                           (0.9, "pass"), (0.95, "pass"), (None, "info")]:
        c.eq(f"句子涵蓋率 {coverage}",
             sev(row(make_raw(render_gap={"sentence_coverage": coverage})), "content.render_gap"),
             want)
    c.eq("門檻常數", (m.RENDER_ISSUE_BELOW, m.RENDER_WARNING_BELOW), (0.5, 0.9))
    off = row(make_raw(render_gap={"measured": False, "reason": "使用者以 --skip-render 跳過"}),
              render=False)
    c.eq("關掉渲染比對時標為未量測", sev(off, "content.render_gap"), "not_measured")
    c.eq("未量測時涵蓋率是 None", off["sentenceCoverage"], None)
    failed = row(make_raw(render_gap={"measured": False, "reason": "Chromium did not start"}))
    c.eq("渲染失敗時標為未量測", sev(failed, "content.render_gap"), "not_measured")
    c.true("渲染失敗的原因放在證據裡",
           "Chromium did not start" in json.dumps(find(failed, "content.render_gap")["evidence"]))

    # --- 結構化資料 ---
    broken = make_raw(structured_data={"parse_errors": [{"block": 0, "error": "invalid JSON"}]})
    c.eq("JSON-LD 語法錯誤是 issue", sev(row(broken), "structured_data.jsonld"), "issue")
    c.eq("語法錯誤數攤平", row(broken)["jsonLdErrors"], 1)
    c.eq("沒有 JSON-LD 只是資訊",
         sev(row(make_raw(structured_data={"entity_count": 0, "types": [],
                                           "has_organization": False})),
             "structured_data.jsonld"), "info")
    faq = make_raw(structured_data={"has_faqpage": True, "faq_answers_not_in_visible_text": [
        {"question": "Q?", "answer_head": "A"}]})
    c.eq("FAQ 答案不在可見內容是 warning", sev(row(faq), "structured_data.faq_visible"), "warning")
    c.eq("FAQ 都對得上",
         sev(row(make_raw(structured_data={"has_faqpage": True})), "structured_data.faq_visible"),
         "pass")

    # --- robots.txt 宣告 ---
    def declared(*bots):
        return sev(row(make_raw(bots=list(bots))), "robots.declared")

    c.eq("高影響的檢索型 bot 被 robots.txt 擋是 issue",
         declared(make_bot("OAI-SearchBot", allowed=False, code="declared_disallowed")), "issue")
    c.eq("中影響也是 issue",
         declared(make_bot("X", impact="medium", allowed=False, code="declared_disallowed")),
         "issue")
    c.eq("低影響是 warning",
         declared(make_bot("DuckAssistBot", impact="low", allowed=False,
                           code="declared_disallowed")), "warning")
    c.eq("只擋訓練用 bot 不是問題",
         declared(make_bot("GPTBot", purpose="training", impact="none", allowed=False,
                           code="declared_disallowed"), make_bot("OAI-SearchBot")), "info")
    r = row(make_raw(bots=[make_bot("OAI-SearchBot", allowed=False, code="declared_disallowed"),
                           make_bot("GPTBot", purpose="training", impact="none")]))
    c.eq("被 robots.txt 擋的 bot 攤平", r["aiBotsDisallowedByRobots"], ["OAI-SearchBot"])
    c.true("結論點名被擋的 bot", "OAI-SearchBot" in find(r, "robots.declared")["message"])
    none = row(make_raw(robots_txt_present=False,
                        robots_txt={"url": "https://shop.example/robots.txt", "status": 404,
                                    "error": None}))
    c.eq("沒有 robots.txt 時宣告層通過", sev(none, "robots.declared"), "pass")
    c.eq("robots.txt 回 404 只是資訊", sev(none, "site.robots_txt"), "info")
    c.eq("robots.txt 回 503 是 warning",
         sev(row(make_raw(robots_txt_present=False,
                          robots_txt={"url": "u", "status": 503, "error": None})),
             "site.robots_txt"), "warning")
    c.eq("robots.txt 連不上是 warning",
         sev(row(make_raw(robots_txt_present=False,
                          robots_txt={"url": "u", "status": None, "error": "timeout"})),
             "site.robots_txt"), "warning")

    # --- AI 爬蟲實測 ---
    def live(*bots, **kw):
        return row(make_raw(bots=list(bots)), **kw)

    r = live(make_bot("OAI-SearchBot", code="http_block"), make_bot("PerplexityBot"))
    c.eq("高影響的檢索型 bot 實測被擋是 issue", sev(r, "site.ai_crawlers_live"), "issue")
    c.eq("被擋的 bot 攤平", r["aiBotsBlocked"], ["OAI-SearchBot"])
    c.true("結論寫出狀態碼", "403" in find(r, "site.ai_crawlers_live")["message"])
    r = live(make_bot("GPTBot", purpose="training", impact="none", code="http_block"),
             make_bot("OAI-SearchBot"))
    c.eq("只有訓練用 bot 實測被擋不升級成 issue", sev(r, "site.ai_crawlers_live"), "info")
    c.eq("訓練用 bot 被擋仍列在攤平欄位", r["aiBotsBlocked"], ["GPTBot"])
    c.eq("低影響的檢索型 bot 被擋是 warning",
         sev(live(make_bot("DuckAssistBot", impact="low", code="differential_size")),
             "site.ai_crawlers_live"), "warning")
    r = live(make_bot("Amazonbot", code="intermittent"), make_bot("OAI-SearchBot"))
    c.eq("間歇性阻擋是 warning", sev(r, "site.ai_crawlers_live"), "warning")
    c.eq("間歇性阻擋攤平", (r["aiBotsIntermittent"], r["aiBotsBlocked"]), (["Amazonbot"], []))
    entry = find(r, "site.ai_crawlers_live")["evidence"]["intermittent"][0]
    c.eq("間歇性阻擋的證據帶 k/N", (entry["blocked_samples"], entry["samples"]), (1, 3))
    c.true("結論寫出 k/N", "1 of 3" in find(r, "site.ai_crawlers_live")["message"])
    r = live(make_bot("A", code="skipped"), make_bot("B", code="skipped"))
    c.eq("全部跳過時標為未量測", sev(r, "site.ai_crawlers_live"), "not_measured")
    c.eq("未量測時攤平欄位是 None", r["aiBotsBlocked"], None)
    r = live(make_bot("OAI-SearchBot", code="http_block"), ai=False)
    c.eq("沒要求實測時標為未量測", sev(r, "site.ai_crawlers_live"), "not_measured")
    r = live(make_bot("PerplexityBot", allowed=False, code="declared_disallowed"),
             make_bot("OAI-SearchBot"))
    c.eq("宣告已擋而沒實測的 bot 不算實測被擋", sev(r, "site.ai_crawlers_live"), "pass")
    c.eq("沒實測的 bot 列在證據裡",
         find(r, "site.ai_crawlers_live")["evidence"]["not_tested"], ["PerplexityBot"])
    c.eq("無法判定的 bot 只是資訊",
         sev(live(make_bot("OAI-SearchBot", code="server_error")), "site.ai_crawlers_live"),
         "info")

    # --- sitemap ---
    c.eq("有 sitemap", sev(row(), "site.sitemap"), "pass")
    c.eq("sitemap 網址攤平", row()["sitemapUrl"], "https://shop.example/sitemap.xml")
    missing = {"sitemap_url": None, "source": "default", "status": 404, "url_count": 0,
               "pages": []}
    c.eq("找不到 sitemap 是 warning", sev(row(sitemap_info=missing), "site.sitemap"), "warning")
    c.eq("沒查 sitemap 時標為未量測", sev(row(sitemap_info=None), "site.sitemap"), "not_measured")

    # --- 不是網站第一頁的列:沒有網站層級的結論 ---
    r = row(make_raw(bots=[make_bot("OAI-SearchBot", code="skipped")]), entry=False)
    c.eq("非第一頁沒有 site.* 結論", [f["check"] for f in r["findings"]
                                       if f["check"].startswith("site.")], [])
    c.eq("非第一頁的頁面層級檢查仍完整", sorted(f["check"] for f in r["findings"]),
         sorted(m.PAGE_CHECKS))
    c.eq("非第一頁的網站層級攤平欄位是 None",
         (r["aiBotsBlocked"], r["aiBotsIntermittent"], r["sitemapUrl"], r["isSiteEntry"]),
         (None, None, None, False))

    # --- 沒有頁面量測結果時不能中斷 ---
    r = row(facts=None)
    c.eq("沒有頁面量測時該類檢查標為未量測", sev(r, "onpage.title"), "not_measured")
    c.eq("沒有頁面量測時 indexable 是 None", r["indexable"], None)
    c.eq("沒有頁面量測時狀態碼取自稽核結果", r["httpStatus"], 200)

    # --- 排序與計數 ---
    r = row(shell, facts=facts_for(page("", "<p>x</p>", lang="")))
    order = [m.SEVERITIES.index(f["severity"]) for f in r["findings"]]
    c.eq("結論依嚴重度排序,issue 在前", order, sorted(order))
    c.eq("issueCount 等於 issue 筆數",
         r["issueCount"], sum(f["severity"] == "issue" for f in r["findings"]))
    c.eq("warningCount 等於 warning 筆數",
         r["warningCount"], sum(f["severity"] == "warning" for f in r["findings"]))

    # --- 文字:全英文、不含禁用字眼 ---
    worst_bots = [make_bot("OAI-SearchBot", code="http_block"),
                  make_bot("PerplexityBot", code="challenge_page"),
                  make_bot("Perplexity-User", code="differential_status"),
                  make_bot("DuckAssistBot", impact="low", code="differential_size"),
                  make_bot("Bingbot", code="network_error"),
                  make_bot("Amazonbot", code="intermittent"),
                  make_bot("Claude-User", code="server_error"),
                  make_bot("ChatGPT-User", impact="medium", allowed=False, code="ok",
                           robots_txt="may_ignore"),
                  make_bot("Applebot", allowed=False, code="declared_disallowed",
                           declared_via="Googlebot"),
                  make_bot("GPTBot", purpose="training", impact="none", allowed=False,
                           code="declared_disallowed"),
                  make_bot("CCBot", purpose="training", impact="none", allowed=None,
                           code="ok", basis="parse-error: 壞掉")]
    rows = [row(), bare, dup, row(shell), row(short), row(broken), row(faq), none, off, failed,
            row(make_raw(bots=worst_bots), facts=noindex, sitemap_info=missing),
            row(make_raw(bots=worst_bots), facts=two, entry=False),
            row(facts=None, sitemap_info=None, ai=False, render=False)]
    messages = [f["message"] for r in rows for f in r["findings"]]
    c.true("蒐集到夠多訊息", len(messages) > 150)
    c.eq("訊息不含中日韓文字", [t for t in messages if CJK_RE.search(t)], [])
    c.eq("訊息不含禁用字眼",
         [t for t in messages if any(w in t.lower() for w in FORBIDDEN)], [])
    c.eq("訊息都以句點結尾、不是空字串",
         [t for t in messages if not t.strip() or not t.rstrip().endswith(".")], [])
    c.eq("訊息沒有殘留的格式化痕跡",
         [t for t in messages if "None" in t or "{" in t or "  " in t], [])

    # --- 失敗列 ---
    e = m.error_row(PAGE_URL, "The page returned HTTP 404.", http_status=404)
    c.eq("失敗列", (e["url"], e["error"], e["findings"], e["issueCount"], e["warningCount"],
                    e["httpStatus"]),
         (PAGE_URL, "The page returned HTTP 404.", [], None, None, 404))
    c.eq("失敗列與一般列的欄位相同", list(e), list(row()))
    c.eq("沒給狀態碼時是 None", m.error_row(PAGE_URL, "x")["httpStatus"], None)


# --------------------------------------------------------------------------
# 請求前的位址檢查(SSRF 防護)
# --------------------------------------------------------------------------

class FakeResolver:
    def __init__(self, table: dict) -> None:
        self.table = table
        self.calls: list[str] = []

    def __call__(self, host: str) -> list[str]:
        self.calls.append(host)
        answer = self.table.get(host, [])
        if isinstance(answer, Exception):
            raise answer
        return answer


def check_netguard(c: Checker) -> None:
    m = load("netguard")
    resolver = FakeResolver({
        "example.com": ["93.184.216.34"],
        "v6.example.com": ["2606:2800:220:1:248:1893:25c8:1946"],
        "rebind.example.com": ["10.0.0.5"],
        "mixed.example.com": ["93.184.216.34", "127.0.0.1"],
        "loop6.example.com": ["::1"],
        "linklocal.example.com": ["fe80::1%en0"],
        "mapped.example.com": ["::ffff:10.0.0.1"],
        "metadata.example.com": ["169.254.169.254"],
        # IPv6 位址裡包著 IPv4:經過 NAT64 或 6to4 閘道時,實際到達的是裡面那個位址。
        "nat64.example.com": ["64:ff9b::a00:5"],
        "nat64-meta.example.com": ["64:ff9b::a9fe:a9fe"],
        "sixtofour.example.com": ["2002:a00:5::1"],
        "nat64-public.example.com": ["64:ff9b::5db8:d822"],
        "broken.example.com": OSError("dns failure"),
        "junk.example.com": ["not-an-address"],
    })
    guard = m.Guard(resolver=resolver)

    c.eq("公開網域通過", guard.check("example.com"), None)
    c.eq("公開 IPv6 通過", guard.check("v6.example.com"), None)
    c.eq("NAT64 位址裡包的是公開 IPv4 時通過", guard.check("nat64-public.example.com"), None)
    for host in ["nat64.example.com", "nat64-meta.example.com", "sixtofour.example.com",
                 "64:ff9b::a00:5"]:
        c.raises_as(f"擋下包著內部 IPv4 的 IPv6 位址 {host}", m.BlockedAddress, guard.check, host)
    for host in ["rebind.example.com", "mixed.example.com", "loop6.example.com",
                 "linklocal.example.com", "mapped.example.com", "metadata.example.com",
                 "broken.example.com", "nxdomain.example.com", "junk.example.com"]:
        c.raises_as(f"擋下 {host}", m.BlockedAddress, guard.check, host)

    before = len(resolver.calls)
    for host in ["10.0.0.5", "127.0.0.1", "169.254.169.254", "::1", "localhost",
                 "foo.internal", "printer.local", "intranet", "0x7f.0.0.1", ""]:
        c.raises_as(f"擋下 {host!r}", m.BlockedAddress, guard.check, host)
    c.eq("公開 IP 位址通過", guard.check("93.184.216.34"), None)
    c.eq("名稱本身就看得出來的,不必查 DNS", len(resolver.calls), before)

    fresh = m.Guard(resolver=resolver)
    resolver.calls.clear()
    fresh.check("Example.COM.")
    fresh.check("example.com")
    c.eq("主機名稱正規化後才查,而且有快取", resolver.calls, ["example.com"])
    expired = m.Guard(resolver=resolver, ttl=0)
    resolver.calls.clear()
    expired.check("example.com")
    expired.check("example.com")
    c.eq("快取過期後重查", len(resolver.calls), 2)

    exc = c.raises_as("錯誤是英文且點名主機", m.BlockedAddress, guard.check, "rebind.example.com")
    c.true("錯誤訊息點名主機", exc is not None and "rebind.example.com" in str(exc))
    c.false("錯誤訊息是英文", exc is not None and CJK_RE.search(str(exc)))

    allow = m.Guard(allow_hosts=["127.0.0.1"], resolver=resolver)
    c.eq("點名放行的主機通過", allow.check("127.0.0.1"), None)
    c.raises_as("放行是逐一比對,不是整個關掉", m.BlockedAddress, allow.check, "10.0.0.5")
    c.raises_as("放行 127.0.0.1 不等於放行 localhost", m.BlockedAddress, allow.check, "localhost")
    c.eq("allow_hosts 與是否啟用", (allow.allow_hosts, guard.allow_hosts),
         (frozenset({"127.0.0.1"}), frozenset()))

    # addresses():可以連去哪些位址。過濾代理用它把連線釘在檢查過的位址上。
    c.eq("回傳檢查過的位址", guard.addresses("example.com"), ["93.184.216.34"])
    c.eq("IP 位址原樣回傳", guard.addresses("93.184.216.34"), ["93.184.216.34"])
    c.eq("IPv6 位址原樣回傳", guard.addresses("[2606:2800:220:1::1]"), ["2606:2800:220:1::1"])
    c.raises_as("位址不公開時同樣擋下", m.BlockedAddress, guard.addresses, "rebind.example.com")
    named = m.Guard(allow_hosts=["dev.test", "nodns.test", "127.0.0.1"],
                    resolver=FakeResolver({"dev.test": ["127.0.0.1"]}))
    c.eq("放行的名稱回傳解析結果", named.addresses("dev.test"), ["127.0.0.1"])
    c.eq("放行的 IP 原樣回傳", named.addresses("127.0.0.1"), ["127.0.0.1"])
    c.eq("放行但查不到的名稱交給系統解析", named.addresses("nodns.test"), ["nodns.test"])


# --------------------------------------------------------------------------
# 對外連線的過濾代理(瀏覽器的流量走這裡)
# --------------------------------------------------------------------------

def proxy_get(proxy_url: str, url: str, timeout: float = 10):
    """經由代理發一個 GET。

    不用 urllib 的 ProxyHandler:它會照作業系統的設定讓某些位址繞過代理
    (macOS 預設包含 169.254/16),測試就會變成真的去連那個位址。
    """
    conn = http.client.HTTPConnection("127.0.0.1", int(proxy_url.rsplit(":", 1)[1]),
                                      timeout=timeout)
    try:
        conn.request("GET", url)
        resp = conn.getresponse()
        return resp.status, resp.read()
    finally:
        conn.close()


class OnceThenBlocked:
    """第一次回答本機位址,之後一律拒絕:模擬 DNS 答案在兩次連線之間改變。"""

    def __init__(self, blocked_error) -> None:
        self.calls = 0
        self._error = blocked_error

    def addresses(self, host: str) -> list[str]:
        self.calls += 1
        if self.calls == 1:
            return ["127.0.0.1"]
        raise self._error(f"{host} resolves to a non-public address (10.0.0.5).")


def check_proxy(c: Checker) -> None:
    ng, m = load("netguard"), load("egress_proxy")
    try:
        srv = ThreadingHTTPServer(("127.0.0.1", 0), make_site_handler())
    except PermissionError as exc:
        c.true(f"無法綁定本機連接埠({exc});這一段需要在沙箱外執行", False)
        return
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    resolver = FakeResolver({"fixture.test": ["127.0.0.1"], "evil.test": ["10.0.0.5"]})
    proxy = m.EgressProxy(ng.Guard(allow_hosts=["fixture.test"], resolver=resolver))
    url = proxy.start()
    proxy_port = int(url.rsplit(":", 1)[1])
    try:
        c.true("代理只聽本機", url.startswith("http://127.0.0.1:"))
        c.eq("重複啟動回傳同一個位址", proxy.start(), url)

        # fixture.test 不存在於系統的 DNS。連得上,代表連線去的是代理自己查到的位址。
        status, body = proxy_get(url, f"http://fixture.test:{port}/index.html")
        c.eq("放行的主機:連到檢查過的位址", status, 200)
        c.true("內容原樣轉回", b"</html>" in body.lower() and len(body) > 200)
        c.eq("帶查詢字串的網址照樣轉送",
             proxy_get(url, f"http://fixture.test:{port}/short.html?a=1&b=2")[0], 200)
        c.false("放行的主機不算被擋", proxy.was_blocked("fixture.test"))

        c.eq("沒放行的本機位址:403", proxy_get(url, f"http://127.0.0.1:{port}/index.html")[0], 403)
        c.true("記下被擋的主機", proxy.was_blocked("127.0.0.1"))
        status, body = proxy_get(url, "http://evil.test/secret")
        c.eq("解析到內部位址的名稱:403", status, 403)
        c.true("被擋的回應說明原因", b"non-public" in body)
        c.true("記下被擋的名稱", proxy.was_blocked("evil.test") and proxy.was_blocked("EVIL.test"))
        c.eq("雲端 metadata 位址:403", proxy_get(url, "http://169.254.169.254/latest/meta-data/")[0], 403)

        # CONNECT:HTTPS 與 WebSocket 走這條
        conn = http.client.HTTPConnection("127.0.0.1", proxy_port, timeout=10)
        conn.set_tunnel("fixture.test", port)
        conn.request("GET", "/short.html")
        resp = conn.getresponse()
        c.eq("CONNECT 通道可用", resp.status, 200)
        resp.read()
        conn.close()
        conn = http.client.HTTPConnection("127.0.0.1", proxy_port, timeout=10)
        conn.set_tunnel("10.0.0.9", 443)
        c.raises_as("CONNECT 到內部位址被拒", OSError, conn.request, "GET", "/")
        conn.close()
        c.true("CONNECT 被擋也記下", proxy.was_blocked("10.0.0.9"))
        conn = http.client.HTTPConnection("127.0.0.1", proxy_port, timeout=10)
        conn.set_tunnel("::1", 443)
        c.raises_as("CONNECT 到 IPv6 迴環被拒", OSError, conn.request, "GET", "/")
        conn.close()

        # 不是代理請求的東西:拒絕,而且代理還活著
        for junk in (b"GET /index.html HTTP/1.1\r\nHost: x\r\n\r\n",
                     b"GET ftp://example.com/ HTTP/1.1\r\n\r\n",
                     b"CONNECT nohostport HTTP/1.1\r\n\r\n",
                     b"garbage\r\n\r\n"):
            with socket.create_connection(("127.0.0.1", proxy_port), timeout=10) as raw:
                raw.sendall(junk)
                reply = raw.recv(200)
            c.true(f"拒絕 {junk[:24]!r}", reply.startswith(b"HTTP/1.1 400"))
        c.eq("壞請求之後代理照常服務",
             proxy_get(url, f"http://fixture.test:{port}/index.html")[0], 200)

        # 每一條連線都重新問一次:第一次放行不代表之後都放行
        flip = OnceThenBlocked(ng.BlockedAddress)
        second = m.EgressProxy(flip)
        second_url = second.start()
        try:
            c.eq("第一條連線放行", proxy_get(second_url, f"http://rebind.test:{port}/index.html")[0], 200)
            c.eq("DNS 答案變成內部位址後擋下",
                 proxy_get(second_url, f"http://rebind.test:{port}/index.html")[0], 403)
            c.eq("兩條連線各檢查一次", flip.calls, 2)
        finally:
            second.stop()
    finally:
        proxy.stop()
        srv.shutdown()
    try:
        socket.create_connection(("127.0.0.1", proxy_port), timeout=2).close()
        c.true("stop() 之後不再接受連線", False)
    except OSError:
        c.true("stop() 之後不再接受連線", True)


# --------------------------------------------------------------------------
# 渲染探測的包裝
# --------------------------------------------------------------------------

FAKE_PROBE = """
import json, sys
mode = sys.argv[1]
if mode == "ok":
    print(json.dumps({"main_text": "hello", "rendered_html_bytes": 5, "argv": sys.argv[2:]}))
elif mode == "landed-internal":
    print(json.dumps({"main_text": "secret admin page", "final_url": "http://10.0.0.5/admin"}))
elif mode == "no-chromium":
    print(json.dumps({"error": "Chromium 尚未安裝。"}, ensure_ascii=False), file=sys.stderr)
    sys.exit(2)
elif mode == "crash":
    print("Traceback: 壞掉了", file=sys.stderr)
    sys.exit(1)
elif mode == "garbage":
    print("<html>not json</html>")
"""


class FakeProxy:
    def __init__(self, blocked=(), fail: bool = False) -> None:
        self.blocked = set(blocked)
        self.fail = fail

    def start(self) -> str:
        if self.fail:
            raise OSError("cannot bind")
        return "http://127.0.0.1:9"

    def was_blocked(self, host: str) -> bool:
        return host in self.blocked


def check_extras(c: Checker) -> None:
    m = load("actor_extras")
    with tempfile.TemporaryDirectory() as tmp:
        fake = Path(tmp) / "fake_probe.py"
        fake.write_text(FAKE_PROBE, encoding="utf-8")

        def run(mode, **kw):
            return m.Extras([sys.executable, str(fake), mode], **kw).run_render_probe(
                "https://a.com/x", 12.0)

        ok = run("ok")
        c.eq("渲染成功", (ok["available"], ok["main_text"]), (True, "hello"))
        c.eq("傳給探測腳本的參數", ok["argv"], ["https://a.com/x", "--timeout", "12.0"])
        guarded = run("ok", proxy=FakeProxy())
        c.eq("有過濾代理時讓瀏覽器走代理", guarded["argv"],
             ["https://a.com/x", "--timeout", "12.0", "--proxy", "http://127.0.0.1:9"])
        c.eq("代理沒擋下任何東西時結果照常", (guarded["available"], guarded["main_text"]),
             (True, "hello"))
        landed = run("landed-internal", proxy=FakeProxy(blocked={"10.0.0.5"}))
        c.eq("主文件落在被擋的位址:丟棄結果", landed["available"], False)
        c.true("丟棄的原因", "non-public" in landed["reason"])
        c.false("被丟棄的內容沒有留在結果裡", "secret" in json.dumps(landed))
        dead = run("ok", proxy=FakeProxy(fail=True))
        c.eq("代理起不來時不渲染,而不是不經過濾就渲染", dead["available"], False)
        c.false("沒有執行探測腳本", "main_text" in dead)
        c.true("代理起不來的原因是英文", dead["reason"] and not CJK_RE.search(dead["reason"]))
        for mode in ("no-chromium", "crash", "garbage"):
            r = run(mode)
            c.eq(f"{mode}:標為不可用", r["available"], False)
            c.true(f"{mode}:原因是英文", r["reason"] and not CJK_RE.search(r["reason"]))
        c.true("沒裝 Chromium 時說明原因", "Chromium" in run("no-chromium")["reason"])

    none = m.Extras(None).run_render_probe("https://a.com/", 5.0)
    c.eq("沒有可用的渲染指令", none["available"], False)
    c.true("原因是英文", none["reason"] and not CJK_RE.search(none["reason"]))
    missing = m.Extras(["/nonexistent/interpreter", "x"]).run_render_probe("https://a.com/", 5.0)
    c.eq("指令不存在時不丟例外", missing["available"], False)
    cwv = m.Extras(None).fetch_crux("https://a.com/", None, 5.0)
    c.eq("不查 Core Web Vitals", cwv["available"], False)
    c.true("不查的原因是英文", not CJK_RE.search(cwv["reason"]))


# --------------------------------------------------------------------------
# 執行流程(本地 fixture 伺服器,經由不需要 Apify 的 CLI)
# --------------------------------------------------------------------------

COUNTER = [0]
COUNTER_LOCK = threading.Lock()


def make_site_handler():
    sys.path.insert(0, str(ROOT / "tests"))
    from test_audit import FixtureHandler

    class SiteHandler(FixtureHandler):
        """在稽核測試的 fixture 站上加 sitemap、轉址與非 HTML 的網址。"""

        def _send(self, status: int, ctype: str, body: bytes, **headers) -> None:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            for key, value in headers.items():
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            base = f"http://{self.headers.get('Host')}"
            path = self.path.split("?")[0]
            if path == "/robots.txt":
                body = (ROOT / "tests" / "fixtures" / "robots.txt").read_bytes()
                return self._send(200, "text/plain; charset=utf-8",
                                  body + f"\nSitemap: {base}/sitemap.xml\n".encode())
            if path == "/sitemap.xml":
                return self._send(200, "application/xml", urlset(
                    f"{base}/index.html", f"{base}/short.html", f"{base}/csr.html",
                    "https://other.example/x", f"{base}/file.pdf"))
            if path == "/file.pdf":
                return self._send(200, "application/pdf", b"%PDF-1.4 fake")
            if path == "/moved":
                return self._send(302, "text/plain", b"", Location="/index.html")
            if path == "/escape":
                return self._send(302, "text/plain", b"", Location="http://10.255.255.1/secret")
            if path == "/js-escape.html":
                html = ("<html><head><title>JS escape</title></head><body><main>"
                        "<p>This sentence is public and stays on the page.</p></main>"
                        "<script>location.href = 'http://10.255.255.1/secret';</script>"
                        "</body></html>")
                return self._send(200, "text/html; charset=utf-8", html.encode())
            if path == "/escape-img":
                return self._send(302, "text/plain", b"",
                                  Location="http://10.255.255.3/pixel.png")
            if path == "/subresources.html":
                html = ("<html><head><title>Subresources</title></head><body><main>"
                        "<p>This sentence is public and stays on the page.</p></main>"
                        '<img src="/escape-img" alt="">'
                        '<iframe src="http://10.255.255.4/frame"></iframe>'
                        "<script>try { new WebSocket('ws://10.255.255.2:8080/ws'); } catch (e) {}"
                        "fetch('http://10.255.255.5/api').catch(function () {});</script>"
                        "</body></html>")
                return self._send(200, "text/html; charset=utf-8", html.encode())
            if path == "/webrtc.html":
                # WebRTC 的 STUN 走 UDP,不經過 HTTP 代理。頁面試著對指定的埠發一個。
                port = "".join(ch for ch in self.path.partition("port=")[2] if ch.isdigit())
                html = ("<html><head><title>WebRTC</title></head><body><main>"
                        '<p id="out">pending</p></main><script>'
                        "document.getElementById('out').textContent = "
                        "'rtc:' + (typeof RTCPeerConnection);"
                        "try { var pc = new RTCPeerConnection({iceServers: "
                        "[{urls: 'stun:127.0.0.1:" + port + "'}]});"
                        "pc.createDataChannel('x');"
                        "pc.createOffer().then(function (o) { return pc.setLocalDescription(o); });"
                        "} catch (e) {}</script></body></html>")
                return self._send(200, "text/html; charset=utf-8", html.encode())
            if path in ("/gz.html", "/zlib-deflate.html", "/raw-deflate.html", "/bomb"):
                html = ("<html><head><title>壓縮</title></head><body><p>壓縮過的頁面</p>"
                        "</body></html>").encode()
                if path == "/bomb":
                    # 12 MB 的同一個字,壓縮後只有十幾 KB。
                    body, coding = gzip.compress(b"a" * 12_000_000), "gzip"
                elif path == "/gz.html":
                    body, coding = gzip.compress(html), "gzip"
                elif path == "/zlib-deflate.html":
                    body, coding = zlib.compress(html), "deflate"
                else:
                    raw = zlib.compressobj(wbits=-zlib.MAX_WBITS)
                    body, coding = raw.compress(html) + raw.flush(), "deflate"
                return self._send(200, "text/html; charset=utf-8", body,
                                  **{"Content-Encoding": coding})
            if path == "/echo-accept-encoding":
                return self._send(200, "text/plain",
                                  (self.headers.get("Accept-Encoding") or "").encode())
            if path == "/drip":
                # 標頭馬上給,內容每 0.4 秒擠一個位元組,總共 12 秒。
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.send_header("Connection", "close")
                self.end_headers()
                try:
                    for _ in range(30):
                        self.wfile.write(b"x")
                        self.wfile.flush()
                        time.sleep(0.4)
                except OSError:
                    pass
                return None
            if path == "/counter.html":
                with COUNTER_LOCK:
                    COUNTER[0] += 1
                    n = COUNTER[0]
                return self._send(200, "text/html; charset=utf-8",
                                  f"<html><head><title>n{n}</title></head>"
                                  f"<body><p>hit {n}</p></body></html>".encode())
            if path == "/slow-for-bots.html":
                if "aeo-audit" in (self.headers.get("User-Agent") or ""):
                    time.sleep(0.5)
                return self._send(200, "text/html; charset=utf-8",
                                  (ROOT / "tests" / "fixtures" / "index.html").read_bytes())
            if path == "/webtransport.html":
                # WebTransport 走 QUIC(UDP),同樣不經過 HTTP 代理。
                port = "".join(ch for ch in self.path.partition("port=")[2] if ch.isdigit())
                html = ("<html><head><title>WebTransport</title></head><body><main>"
                        '<p id="out">pending</p></main><script>'
                        "document.getElementById('out').textContent = "
                        "'wt:' + (typeof WebTransport);"
                        "try { new WebTransport('https://127.0.0.1:" + port + "/'); }"
                        " catch (e) {}</script></body></html>")
                return self._send(200, "text/html; charset=utf-8", html.encode())
            if path == "/big5.html":
                html = ('<html><head><meta http-equiv="Content-Type" content="text/html; '
                        'charset=big5"><title>台北市室內裝修</title></head>'
                        "<body><h1>室內裝修</h1></body></html>")
                return self._send(200, "text/html", html.encode("big5"))
            return super().do_GET()

    return SiteHandler


def run_cli(args: list[str], timeout: int = 600):
    cmd = ["uv", "run", "--script", str(SRC / "runner.py"), *args]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    rows = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
    SEEN_ROWS.extend(row for row in rows if isinstance(row, dict))
    return proc, rows


def site_checks(row: dict) -> list[str]:
    return [f["check"] for f in row["findings"] if f["check"].startswith("site.")]


def severity_of(row: dict, check: str):
    return next((f["severity"] for f in row["findings"] if f["check"] == check), None)


def check_runner(c: Checker) -> None:
    try:
        srv = ThreadingHTTPServer(("127.0.0.1", 0), make_site_handler())
    except PermissionError as exc:
        c.true(f"無法綁定本機連接埠({exc});這一段需要在沙箱外執行", False)
        return
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    local = ["--allow-host", "127.0.0.1"]
    try:
        # --- 多頁:網站層級的檢查只做一次 ---
        proc, rows = run_cli([f"{base}/index.html", "--max-pages", "3", "--confirm", "1",
                              "--no-render", *local])
        c.eq("多頁執行成功", proc.returncode, 0)
        if proc.returncode != 0:
            c.true("stderr:" + proc.stderr[-600:], False)
        c.eq("輸出 3 列", len(rows), 3)
        if len(rows) == 3:
            first, second, third = rows
            c.eq("依 sitemap 的順序,略過起始頁本身",
                 [r["url"] for r in rows],
                 [f"{base}/index.html", f"{base}/short.html", f"{base}/csr.html"])
            c.eq("都沒有錯誤", [r["error"] for r in rows], [None, None, None])
            c.eq("只有第一列是網站第一頁", [r["isSiteEntry"] for r in rows], [True, False, False])
            c.eq("第一列有全部的網站層級檢查", sorted(site_checks(first)),
                 ["site.ai_crawlers_live", "site.robots_txt", "site.sitemap"])
            c.eq("其餘兩列沒有網站層級檢查", (site_checks(second), site_checks(third)), ([], []))
            c.true("實測抓到差別待遇的 bot", "Perplexity-User" in (first["aiBotsBlocked"] or []))
            c.true("實測抓到差別供稿的 bot", "DuckAssistBot" in (first["aiBotsBlocked"] or []))
            c.true("宣告層抓到 robots.txt 擋的 bot",
                   "PerplexityBot" in first["aiBotsDisallowedByRobots"])
            c.eq("AI 爬蟲實測有結論", severity_of(first, "site.ai_crawlers_live"), "issue")
            c.eq("其餘頁面的實測欄位是 None", (second["aiBotsBlocked"], third["aiBotsBlocked"]),
                 (None, None))
            c.eq("找到 sitemap", first["sitemapUrl"], f"{base}/sitemap.xml")
            c.eq("頁面標題", first["title"], "Fixture 測試站")
            c.eq("頁面語言", first["htmlLang"], "zh-Hant")
            c.eq("csr.html 判為 JavaScript 空殼",
                 (third["likelyJsShell"], severity_of(third, "content.static_main")),
                 (True, "issue"))
            c.eq("關掉渲染比對", severity_of(first, "content.render_gap"), "not_measured")
            c.eq("每列都帶稽核時間", [bool(r["auditedAt"]) for r in rows], [True, True, True])
            c.eq("結論不含中日韓文字",
                 [f["message"] for r in rows for f in r["findings"] if CJK_RE.search(f["message"])],
                 [])

        # --- 不能稽核的網址:各自回報,不中斷整批 ---
        proc, rows = run_cli([f"{base}/file.pdf", f"{base}/gone.html", f"{base}/moved",
                              f"{base}/escape", f"{base}/big5.html",
                              "--no-ai-check", "--no-render", *local])
        c.eq("混合批次執行成功", proc.returncode, 0)
        c.eq("每個網址一列", [r["url"] for r in rows],
             [f"{base}/{p}" for p in ("file.pdf", "gone.html", "moved", "escape", "big5.html")])
        if len(rows) == 5:
            pdf, gone, moved, escape, big5 = rows
            c.true("PDF 回報不是 HTML", pdf["error"] and "not an HTML page" in pdf["error"])
            c.eq("PDF 沒有結論", pdf["findings"], [])
            c.true("404 回報狀態碼", gone["error"] and "404" in gone["error"])
            c.eq("404 的狀態碼攤平", gone["httpStatus"], 404)
            c.eq("轉址後的頁面照常稽核", moved["error"], None)
            c.true("最終網址是轉址目標", (moved["finalUrl"] or "").endswith("/index.html"))
            c.eq("轉址次數", moved["redirectCount"], 1)
            c.eq("一次轉址只是資訊", severity_of(moved, "http.status"), "info")
            c.eq("canonical 以最終網址判斷", moved["canonicalStatus"], "missing")
            c.true("轉址到內部位址被擋下",
                   escape["error"] and "non-public" in escape["error"])
            c.eq("被擋下的網址沒有結論", escape["findings"], [])
            c.eq("沒宣告在標頭的 Big5 編碼讀得出標題", big5["title"], "台北市室內裝修")
            c.eq("沒要求實測時標為未量測",
                 severity_of(moved, "site.ai_crawlers_live"), "not_measured")
            c.eq("錯誤訊息是英文",
                 [r["error"] for r in rows if r["error"] and CJK_RE.search(r["error"])], [])

        # --- sitemap 裡有不能稽核的頁面 ---
        proc, rows = run_cli([f"{base}/index.html", "--max-pages", "5", "--no-ai-check",
                              "--no-render", *local])
        c.eq("sitemap 含 PDF 時照樣跑完", (proc.returncode, len(rows)), (0, 4))
        if len(rows) == 4:
            c.eq("別的主機的網址沒有被稽核",
                 [r["url"] for r in rows if "other.example" in r["url"]], [])
            c.true("PDF 那一列是錯誤", rows[3]["error"] and rows[3]["url"].endswith("/file.pdf"))

        # --- 沒有放行時,本機位址在輸入階段就被拒絕 ---
        proc, rows = run_cli([f"{base}/index.html", "--no-ai-check", "--no-render"])
        c.eq("拒絕本機位址:結束碼 2、沒有輸出", (proc.returncode, rows), (2, []))
        c.true("錯誤訊息說明原因", "not a public hostname" in proc.stderr)
        c.false("錯誤訊息不是 traceback", "Traceback" in proc.stderr)
        proc, rows = run_cli(["--max-pages", "99", "https://example.com/"])
        c.eq("超出範圍的參數:結束碼 2", (proc.returncode, rows), (2, []))
        c.true("點名欄位", "maxPagesPerSite" in proc.stderr)

        if "--with-render" in sys.argv:
            # --- 渲染比對(需要 Chromium) ---
            proc, rows = run_cli([f"{base}/csr.html", "--no-ai-check", *local])
            c.eq("渲染比對執行成功", (proc.returncode, len(rows)), (0, 1))
            if rows:
                c.true("量到渲染落差", rows[0]["sentenceCoverage"] is not None
                       and rows[0]["sentenceCoverage"] < 1.0)
                c.true("渲染落差有結論",
                       severity_of(rows[0], "content.render_gap") in ("issue", "warning"))
            proc, rows = run_cli([f"{base}/js-escape.html", "--no-ai-check", *local])
            c.eq("頁面把瀏覽器導向內部位址時,稽核照常完成", (proc.returncode, len(rows)), (0, 1))
            if rows:
                c.eq("渲染落差標為未量測", severity_of(rows[0], "content.render_gap"), "not_measured")
                c.eq("其餘量測還在", rows[0]["title"], "JS escape")

            ng, px, ex = load("netguard"), load("egress_proxy"), load("actor_extras")
            command = ["uv", "run", "--script",
                       str(ROOT / "skills" / "aeo-technical-audit" / "scripts" / "render_probe.py")]

            def render(path, allow=("127.0.0.1",), timeout=15.0):
                proxy = px.EgressProxy(ng.Guard(allow_hosts=allow))
                try:
                    return (ex.Extras(command, proxy=proxy)
                            .run_render_probe(f"{base}/{path}", timeout), proxy)
                finally:
                    proxy.stop()

            plain = ex.Extras(command).run_render_probe(f"{base}/csr.html", 15.0)
            c.true("不經代理時照常渲染(skill 的行為不變)",
                   plain["available"] and "只有在瀏覽器執行" in plain["main_text"])
            ok, proxy = render("csr.html")
            c.true("經代理渲染:JavaScript 加上的句子讀得到",
                   ok["available"] and "只有在瀏覽器執行" in ok.get("main_text", ""))
            c.true("回報最後停在哪個網址", ok.get("final_url", "").endswith("/csr.html"))
            # 沒放行就連不到本機,證明瀏覽器連本機位址也經過代理。
            refused, proxy = render("csr.html", allow=())
            c.eq("沒放行時瀏覽器連不到本機", refused["available"], False)
            c.true("原因是位址不公開", "non-public" in refused.get("reason", ""))
            c.true("是代理擋下的", proxy.was_blocked("127.0.0.1"))
            # 主文件被帶到內部位址:JavaScript 導覽與伺服器端轉址都在連線前擋下。
            for path, label in (("js-escape.html", "JavaScript 導覽"), ("escape", "伺服器端轉址")):
                gone, proxy = render(path, timeout=8.0)
                c.eq(f"{label}到內部位址:丟棄渲染結果", gone["available"], False)
                c.true(f"{label}到內部位址:連線沒有建立", proxy.was_blocked("10.255.255.1"))
            # 主文件沒被帶走時渲染照常,但頁面碰內部位址的每一條路都被擋。
            sub, proxy = render("subresources.html", timeout=8.0)
            c.true("主文件留在原地時照常渲染",
                   sub["available"] and "stays on the page" in sub.get("main_text", ""))
            for host, label in (("10.255.255.2", "WebSocket"), ("10.255.255.3", "子資源的轉址"),
                                ("10.255.255.4", "iframe"), ("10.255.255.5", "fetch")):
                c.true(f"{label}連內部位址被擋", proxy.was_blocked(host))

            # WebRTC:UDP 不經過代理,所以走代理時要整個關掉。
            def stun_seen(run) -> tuple[dict, bool]:
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
                    udp.bind(("127.0.0.1", 0))
                    udp.settimeout(0.5)
                    result = run(f"webrtc.html?port={udp.getsockname()[1]}")
                    try:
                        udp.recvfrom(2048)
                        return result, True
                    except OSError:
                        return result, False

            direct, direct_udp = stun_seen(
                lambda path: ex.Extras(command).run_render_probe(f"{base}/{path}", 10.0))
            c.true("不經代理時 WebRTC 原樣可用(skill 的行為不變)",
                   direct["available"] and "rtc:function" in direct["main_text"])
            proxied, proxied_udp = stun_seen(lambda path: render(path, timeout=10.0)[0])
            c.true("經代理時頁面拿不到 RTCPeerConnection",
                   proxied["available"] and "rtc:undefined" in proxied.get("main_text", ""))
            c.false("經代理時沒有 UDP 封包繞過代理", proxied_udp)
            if not direct_udp:
                print("    (這個環境下不經代理也收不到 STUN 封包,UDP 那一項沒有對照組)")
    finally:
        srv.shutdown()


# --------------------------------------------------------------------------
# 計費與執行控制(假的 Actor,不需要 Apify SDK)
# --------------------------------------------------------------------------

class FakeManager:
    """Apify ChargingManager 的替身。

    hide_prices 模擬本機測試模式:SDK 算得出每個事件還能扣幾次,但價目表是空的。
    """

    def __init__(self, prices=None, limit=None, ppe=True, hide_prices=False) -> None:
        self.prices = {k: Decimal(str(v)) for k, v in (prices or {}).items()}
        self.limit = None if limit is None else Decimal(str(limit))
        self.ppe = ppe
        self.hide_prices = hide_prices
        self.counts: collections.Counter = collections.Counter()

    def calculate_total_charged_amount(self) -> Decimal:
        return sum((self.prices.get(e, Decimal(0)) * n for e, n in self.counts.items()),
                   Decimal(0))

    def calculate_max_event_charge_count_within_limit(self, event: str):
        price = self.prices.get(event)
        if not self.ppe or not price or self.limit is None:
            return None
        return max(0, int((self.limit - self.calculate_total_charged_amount()) // price))

    def get_pricing_info(self):
        return types.SimpleNamespace(
            is_pay_per_event=self.ppe,
            max_total_charge_usd=self.limit if self.limit is not None else Decimal("inf"),
            per_event_prices={} if self.hide_prices else dict(self.prices))


class Killed(BaseException):
    """模擬容器在這一刻被平台收走:不是 Exception,程式裡沒有東西接得住它。"""


class FakeActor:
    """記下 Actor 被叫了什麼。同一個物件跑第二次,就是同一次執行被重新啟動:儲存都還在。

    refuse_push_after:第幾次計費輸出之後平台開始拒收。
    kill_at:已經有這麼多列之後,下一次寫入的瞬間容器被收走。
    fail_push_for:這些網址的結果列寫不進去(錯誤列仍然寫得進去)。
    """

    def __init__(self, manager: FakeManager, refuse_push_after: int | None = None,
                 kill_at: int | None = None, fail_push_for=()) -> None:
        self.manager = manager
        self.refuse_push_after = refuse_push_after
        self.kill_at = kill_at
        self.fail_push_for = set(fail_push_for)
        self.ops: list[tuple[str, str]] = []
        self.pushed: list[tuple[dict, str | None]] = []
        self.values: dict = {}
        self.charges: list[str] = []
        self.status: list[str] = []
        self.failed: str | None = None

    def get_charging_manager(self) -> FakeManager:
        return self.manager

    async def push_data(self, data, *, charged_event_name=None):
        if self.kill_at is not None and len(self.pushed) >= self.kill_at:
            raise Killed()
        if data.get("url") in self.fail_push_for and not data.get("error"):
            raise RuntimeError("storage down")
        # 和 SDK 一樣:平台內建的「每筆資料」事件有定價時,每一筆輸出都會一起扣。
        m = self.manager
        charged = sum(1 for _, name in self.pushed if name)
        item_price = m.prices.get(ITEM_EVENT, Decimal(0)) if m.ppe else Decimal(0)
        if charged_event_name and m.ppe:
            need = m.prices.get(charged_event_name, Decimal(0)) + item_price
            short = (m.limit is not None and need
                     and m.limit - m.calculate_total_charged_amount() < need)
            if short or (self.refuse_push_after is not None
                         and charged >= self.refuse_push_after):
                return types.SimpleNamespace(charged_count=0, event_charge_limit_reached=True)
            m.counts[charged_event_name] += 1
        if item_price:
            m.counts[ITEM_EVENT] += 1
        self.pushed.append((data, charged_event_name))
        self.ops.append(("push", data.get("url")))
        return types.SimpleNamespace(charged_count=1 if charged_event_name and m.ppe else 0,
                                     event_charge_limit_reached=False)

    async def charge(self, event_name, *, count=1):
        self.manager.counts[event_name] += count
        self.charges.append(event_name)
        self.ops.append(("charge", event_name))
        return types.SimpleNamespace(charged_count=count, event_charge_limit_reached=False)

    async def set_value(self, key, value, **_kw):
        # 真的儲存會把值序列化;這裡也照做,存進去的東西之後不會跟著程式裡的物件變。
        self.values[key] = json.loads(json.dumps(value))

    async def get_value(self, key, *, default_value=None):
        return self.values.get(key, default_value)

    async def set_status_message(self, message, **_kw):
        self.status.append(message)

    async def fail(self, *, status_message=None, **_kw):
        self.failed = status_message


class FakeSite:
    """runner.audit_site 的替身:每個起始網址照劇本吐出幾頁("ok"、"error"、"crash"、"surrogate")。

    和真的一樣:done 是這個起始網址先前已經輸出的列數,那幾頁不再做。
    """

    def __init__(self, script: dict) -> None:
        self.script = script
        self.resumed: list[int] = []
        self.shared: list[tuple[int, int]] = []
        self.seen_at_start: list[set] = []
        self.started: list[str] = []
        self.audits: list[str] = []      # 真的做了稽核(有成本)的頁面
        self.probes: dict[str, bool] = {}
        self.closed: list[str] = []
        self.cfgs: list[dict] = []

    def __call__(self, url, cfg, *, can_probe=None, seen=None, sites=None, done=0):
        self.started.append(url)
        self.resumed.append(done)
        self.shared.append((id(seen), id(sites)))
        self.seen_at_start.append(set(seen or ()))
        self.cfgs.append(cfg)
        seen = set() if seen is None else seen
        try:
            probe = False
            if not done:
                probe = bool(cfg["check_ai_crawlers"]) and (can_probe is None or bool(can_probe()))
                self.probes[url] = probe
            for i, kind in enumerate(self.script[url]):
                if i < done:
                    continue
                page_url = url if i == 0 else f"{url}p{i}"
                seen.add(page_url)
                row = {"url": page_url, "error": None, "isSiteEntry": i == 0, "rawAuditKey": None}
                if kind == "crash":
                    raise RuntimeError("boom")
                if kind == "error":
                    row["error"] = "The page returned HTTP 404."
                    yield row, None
                    continue
                self.audits.append(page_url)
                live = "ok" if (probe and i == 0) else "skipped"
                raw = make_raw(bots=[make_bot("OAI-SearchBot", code=live)])
                if kind == "surrogate":
                    # JSON-LD 裡寫 "\ud83d":合法的 JSON,解出來卻是不成對的代理字元。
                    row["title"] = "half an emoji \ud83d here"
                    raw["structured_data"]["types"] = ["\ud83d"]
                yield row, raw
        finally:
            self.closed.append(url)


A_URL, B_URL = "https://a.example/", "https://b.example/"
PRICES = {"page-audited": "0.01", "ai-crawler-check": "0.05"}
ITEM_EVENT = "apify-default-dataset-item"


def check_actor_run(c: Checker) -> None:
    m = load("actor_run")
    c.eq("事件名稱", (m.PAGE_EVENT, m.SITE_EVENT), ("page-audited", "ai-crawler-check"))

    def run(actor, raw_input, site, **kw):
        return asyncio.run(m.run(actor, raw_input, audit_site=site, **kw))

    # --- 花費上限還容得下哪些事件 ---
    c.true("不是按事件計費:一律可以", m.affords(FakeManager(PRICES, 0, ppe=False), ["page-audited"]))
    c.true("沒有上限:一律可以",
           m.affords(FakeManager(PRICES), ["page-audited", "ai-crawler-check"]))
    c.true("單一事件:夠", m.affords(FakeManager(PRICES, "0.02"), ["page-audited"]))
    c.false("單一事件:不夠", m.affords(FakeManager(PRICES, "0.005"), ["page-audited"]))
    c.true("兩個事件一起:剛好夠",
           m.affords(FakeManager(PRICES, "0.06"), ["page-audited", "ai-crawler-check"]))
    c.false("兩個事件一起:各自夠但加起來不夠",
            m.affords(FakeManager(PRICES, "0.055"), ["page-audited", "ai-crawler-check"]))
    c.true("沒定價的事件不佔額度",
           m.affords(FakeManager({"page-audited": "0.01"}, "0.01"),
                     ["page-audited", "ai-crawler-check"]))
    flat = {"page-audited": 1, "ai-crawler-check": 1}
    c.true("查不到單價時保守估計:每個都還能扣兩次才算夠",
           m.affords(FakeManager(flat, 2, hide_prices=True), ["page-audited", "ai-crawler-check"]))
    c.false("查不到單價時保守估計:各只剩一次就不算夠",
            m.affords(FakeManager(flat, 1, hide_prices=True), ["page-audited", "ai-crawler-check"]))

    # --- 有沒有真的發出 AI 爬蟲實測 ---
    c.true("有實測結果", m.probe_ran(make_raw()))
    c.true("被擋也算有實測", m.probe_ran(make_raw(bots=[make_bot("GPTBot", code="http_block")])))
    c.false("全部跳過", m.probe_ran(make_raw(bots=[make_bot("GPTBot", code="skipped")])))
    c.false("全部被 robots.txt 擋而沒實測",
            m.probe_ran(make_raw(bots=[make_bot("GPTBot", code="declared_disallowed")])))
    c.false("沒有 bot", m.probe_ran(make_raw(bots=[])))

    # --- 本機測試用的放行名單 ---
    env = {"AEO_ACTOR_ALLOW_HOSTS": " 127.0.0.1, Dev.Test ,,"}
    c.eq("本機:讀環境變數", m.allow_hosts_from_env(env, at_home=False),
         frozenset({"127.0.0.1", "dev.test"}))
    c.eq("在 Apify 平台上一律忽略", m.allow_hosts_from_env(env, at_home=True), frozenset())
    c.eq("沒設定", m.allow_hosts_from_env({}, at_home=False), frozenset())

    # --- 一般情況:沒有花費上限 ---
    site = FakeSite({A_URL: ["ok", "error"], B_URL: ["ok", "ok"]})
    actor = FakeActor(FakeManager(PRICES))
    summary = run(actor, {"urls": [A_URL, B_URL], "maxPagesPerSite": 2}, site)
    c.eq("摘要", summary, {"audited": 3, "failed": 1, "stopped_at_limit": False})
    c.eq("輸出順序與計費事件", [(row["url"], event) for row, event in actor.pushed],
         [(A_URL, "page-audited"), (A_URL + "p1", None),
          (B_URL, "page-audited"), (B_URL + "p1", "page-audited")])
    c.eq("原始稽核結果與進度紀錄存進 key-value store", sorted(actor.values),
         ["AUDIT-STATE", "raw-0000", "raw-0001", "raw-0002"])
    c.eq("列上的 rawAuditKey 指向它", [row["rawAuditKey"] for row, _ in actor.pushed],
         ["raw-0000", None, "raw-0001", "raw-0002"])
    c.eq("存的是完整的原始結果", actor.values["raw-0000"]["tool"], "aeo-technical-audit")
    c.eq("每個網站的實測計費一次", actor.charges, ["ai-crawler-check", "ai-crawler-check"])
    c.eq("錯誤列不計費", actor.manager.counts["page-audited"], 3)
    c.eq("每個網站的產生器都收掉", site.closed, [A_URL, B_URL])
    c.eq("沒有標成失敗", actor.failed, None)
    c.true("結束訊息報頁數", actor.status and "3" in actor.status[-1])
    c.false("結束訊息是英文", any(CJK_RE.search(msg) for msg in actor.status))
    c.eq("設定值傳給稽核流程", (site.cfgs[0]["max_pages_per_site"], site.cfgs[0]["allow_hosts"]),
         (2, frozenset()))

    # --- 不做 AI 爬蟲實測就不收那一筆 ---
    site = FakeSite({A_URL: ["ok"]})
    actor = FakeActor(FakeManager(PRICES))
    run(actor, {"urls": [A_URL], "checkAiCrawlers": False}, site)
    c.eq("沒做實測:不計 ai-crawler-check", (actor.charges, len(actor.pushed)), ([], 1))

    # --- 花費上限:做完付得起的就停,不做付不起的工作 ---
    site = FakeSite({A_URL: ["ok", "ok", "ok"], B_URL: ["ok"]})
    actor = FakeActor(FakeManager(PRICES, "0.07"))
    summary = run(actor, {"urls": [A_URL, B_URL], "maxPagesPerSite": 3}, site)
    c.eq("到上限就停", summary, {"audited": 2, "failed": 0, "stopped_at_limit": True})
    c.eq("付不起的頁面沒有被稽核", site.audits, [A_URL, A_URL + "p1"])
    c.eq("下一個網站沒有開始", site.started, [A_URL])
    c.true("沒有超收", actor.manager.calculate_total_charged_amount() <= Decimal("0.07"))
    c.eq("中途停下時產生器也收掉", site.closed, [A_URL])
    c.true("結束訊息說明是花費上限", actor.status and "spending limit" in actor.status[-1])

    # --- 上限不夠付實測:跳過實測,頁面照做 ---
    site = FakeSite({A_URL: ["ok", "ok", "ok"], B_URL: ["ok"]})
    actor = FakeActor(FakeManager(PRICES, "0.03"))
    summary = run(actor, {"urls": [A_URL, B_URL], "maxPagesPerSite": 3}, site)
    c.eq("付不起實測就不做實測", (site.probes[A_URL], actor.charges), (False, []))
    c.eq("頁面照做到上限", summary, {"audited": 3, "failed": 0, "stopped_at_limit": True})

    # --- 一開始就沒有額度 ---
    site = FakeSite({A_URL: ["ok"]})
    actor = FakeActor(FakeManager(PRICES, "0.005"))
    summary = run(actor, {"urls": [A_URL]}, site)
    c.eq("沒額度:什麼都不做", (summary, site.started, actor.pushed),
         ({"audited": 0, "failed": 0, "stopped_at_limit": True}, [], []))

    # --- 平台內建的每筆資料費用有定價時,事前估算要一起算,不做白工 ---
    site = FakeSite({A_URL: ["ok", "ok", "ok"]})
    actor = FakeActor(FakeManager({**PRICES, ITEM_EVENT: "0.01"}, "0.03"))
    summary = run(actor, {"urls": [A_URL], "maxPagesPerSite": 3}, site)
    c.eq("每筆資料的費用算進去之後只夠一頁", summary,
         {"audited": 1, "failed": 0, "stopped_at_limit": True})
    c.eq("沒有稽核付不起的那一頁", site.audits, [A_URL])
    c.eq("實測也因為付不起而跳過", (site.probes[A_URL], actor.charges), (False, []))
    c.true("沒有超收(含每筆資料的費用)",
           actor.manager.calculate_total_charged_amount() <= Decimal("0.03"))

    # --- 事前估算過了,平台仍拒收 ---
    site = FakeSite({A_URL: ["ok", "ok", "ok"]})
    actor = FakeActor(FakeManager(PRICES), refuse_push_after=1)
    summary = run(actor, {"urls": [A_URL], "maxPagesPerSite": 3}, site)
    c.eq("平台拒收就停", summary, {"audited": 1, "failed": 0, "stopped_at_limit": True})
    c.eq("被拒收之後沒有再做下一頁", site.audits, [A_URL, A_URL + "p1"])

    # --- 一個網站的流程意外出錯:記一列錯誤,下一個網站照做 ---
    site = FakeSite({A_URL: ["ok", "crash"], B_URL: ["ok"]})
    actor = FakeActor(FakeManager(PRICES))
    log = io.StringIO()
    with contextlib.redirect_stderr(log):
        summary = run(actor, {"urls": [A_URL, B_URL], "maxPagesPerSite": 2}, site)
    c.true("例外的來龍去脈寫進記錄", "RuntimeError: boom" in log.getvalue())
    c.eq("出錯的網站不中斷整批", summary, {"audited": 2, "failed": 1, "stopped_at_limit": False})
    c.eq("出錯那一列不計費", [(row["url"], event) for row, event in actor.pushed],
         [(A_URL, "page-audited"), (A_URL, None), (B_URL, "page-audited")])
    crashed = actor.pushed[1][0]
    c.true("錯誤列說明原因而且是英文",
           crashed["error"] and "RuntimeError" in crashed["error"]
           and not CJK_RE.search(crashed["error"]))
    c.eq("錯誤列的欄位和一般列一致", set(crashed), set(load("findings").ROW_KEYS))

    # --- 不是按事件計費(例如擁有者自己執行) ---
    site = FakeSite({A_URL: ["ok", "ok"]})
    actor = FakeActor(FakeManager(ppe=False))
    summary = run(actor, {"urls": [A_URL], "maxPagesPerSite": 2}, site)
    c.eq("不計費時全部照做", summary, {"audited": 2, "failed": 0, "stopped_at_limit": False})

    # --- 輸入不合法 ---
    site = FakeSite({})
    actor = FakeActor(FakeManager(PRICES))
    summary = run(actor, {"urls": [], "maxPagesPerSite": 2}, site)
    c.eq("輸入不合法:不執行", (summary, site.started, actor.pushed), (None, [], []))
    c.true("標成失敗並點名欄位", actor.failed and "urls" in actor.failed)
    actor = FakeActor(FakeManager(PRICES))
    run(actor, {"urls": ["http://127.0.0.1:8000/"]}, FakeSite({}))
    c.true("本機位址預設被拒", actor.failed and "not a public hostname" in actor.failed)
    site = FakeSite({"http://127.0.0.1:8000/": ["ok"]})
    actor = FakeActor(FakeManager(PRICES))
    summary = run(actor, {"urls": ["http://127.0.0.1:8000/"]}, site,
                  allow_hosts=frozenset({"127.0.0.1"}))
    c.eq("放行名單讓本機位址通過,並傳給稽核流程",
         (summary and summary["audited"], site.cfgs and site.cfgs[0]["allow_hosts"]),
         (1, frozenset({"127.0.0.1"})))


# --------------------------------------------------------------------------
# 組裝成可以上傳到 Apify 的資料夾
# --------------------------------------------------------------------------

def load_build():
    spec = importlib.util.spec_from_file_location("apify_build", ROOT / "apify" / "build.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def tree_digest(root: Path, files: list[str]) -> list[str]:
    return [hashlib.sha256((root / f).read_bytes()).hexdigest() for f in files]


def run_built_actor(out: Path, actor_input: dict, storage: Path | None = None, **env_extra):
    """在組裝好的資料夾裡用真的 Apify SDK 跑一次 main.py(本機儲存、計費測試模式)。

    給 storage 就用那個資料夾而且啟動時不清空:對同一個資料夾跑第二次,
    就是同一次執行被平台重新啟動。
    """
    with tempfile.TemporaryDirectory() as tmp:
        storage = Path(tmp) if storage is None else storage
        store = storage / "key_value_stores" / "default"
        store.mkdir(parents=True, exist_ok=True)
        (store / "INPUT.json").write_text(json.dumps(actor_input), encoding="utf-8")
        env = {**os.environ, "ACTOR_TEST_PAY_PER_EVENT": "true",
               "APIFY_PURGE_ON_START": "false", "CRAWLEE_PURGE_ON_START": "false",
               "AEO_ACTOR_ALLOW_HOSTS": "127.0.0.1",
               "APIFY_LOCAL_STORAGE_DIR": str(storage), "CRAWLEE_STORAGE_DIR": str(storage),
               **env_extra}
        proc = subprocess.run(
            ["uv", "run", "--quiet", "--with-requirements", str(out / "requirements.txt"),
             "python", "src/main.py"],
            cwd=out, env=env, capture_output=True, text=True, timeout=900)

        def items(name: str) -> list[dict]:
            folder = storage / "datasets" / name
            return [json.loads(f.read_text(encoding="utf-8"))
                    for f in sorted(folder.glob("[0-9]*.json"))] if folder.is_dir() else []

        raws = {f.name: json.loads(f.read_text(encoding="utf-8"))
                for f in store.glob("raw-[0-9][0-9][0-9][0-9]")}
        events = collections.Counter(e["event_name"] for e in items("charging-log"))
        rows = items("default")
        SEEN_ROWS.extend(rows)
        return proc, rows, raws, events


def check_apify_run(c: Checker, out: Path, base: str) -> None:
    """--with-apify:計費那一段是對著替身測的,這裡確認真的 SDK 也照著走。"""
    quick = {"renderCheck": False, "probeConfirmations": 1}

    proc, rows, raws, events = run_built_actor(
        out, {"urls": [f"{base}/index.html"], "maxPagesPerSite": 2, **quick})
    c.eq("SDK:執行成功、輸出 2 列", (proc.returncode, len(rows)), (0, 2))
    if proc.returncode != 0:
        c.true("stderr:" + proc.stderr[-600:], False)
    c.eq("SDK:原始結果存進 key-value store", sorted(raws), ["raw-0000", "raw-0001"])
    c.eq("SDK:列上的 rawAuditKey", [r["rawAuditKey"] for r in rows], ["raw-0000", "raw-0001"])
    c.true("SDK:原始結果是完整的稽核 JSON", all("bots" in raw for raw in raws.values()))
    c.eq("SDK:每頁計一次、每站的實測計一次",
         (events["page-audited"], events["ai-crawler-check"]), (2, 1))
    c.false("SDK:輸出列是英文", any(CJK_RE.search(f["message"]) for r in rows
                                 for f in r["findings"]))

    # 計費測試模式下每個事件 1 美元(含平台內建的每筆資料事件),上限 2 美元只夠一頁。
    proc, rows, raws, events = run_built_actor(
        out, {"urls": [f"{base}/index.html"], "maxPagesPerSite": 3, **quick},
        ACTOR_MAX_TOTAL_CHARGE_USD="2")
    c.eq("SDK:花費上限只夠一頁時輸出 1 列", (proc.returncode, len(rows)), (0, 1))
    c.eq("SDK:付不起的實測沒有做也沒有收", (events["ai-crawler-check"], events["page-audited"]),
         (0, 1))
    if rows:
        live = next(f for f in rows[0]["findings"] if f["check"] == "site.ai_crawlers_live")
        c.eq("SDK:實測標為未量測並說明是花費上限",
             (live["severity"], "spending limit" in live["message"]), ("not_measured", True))
    c.true("SDK:結束訊息說明停在花費上限", "spending limit" in proc.stderr + proc.stdout)

    proc, rows, raws, events = run_built_actor(
        out, {"urls": [f"{base}/no-such-page.html"], **quick})
    c.eq("SDK:抓不到的頁面輸出一列錯誤", (proc.returncode, [bool(r["error"]) for r in rows]),
         (0, [True]))
    c.eq("SDK:錯誤列不計費", (events["page-audited"], events["ai-crawler-check"], raws),
         (0, 0, {}))

    # 同一次執行被重新啟動(平台搬移容器,或使用者按 Resurrect):儲存都還在。
    with tempfile.TemporaryDirectory() as keep:
        again = {"urls": [f"{base}/index.html"], "maxPagesPerSite": 2, **quick}
        run_built_actor(out, again, storage=Path(keep))
        proc, rows, raws, events = run_built_actor(out, again, storage=Path(keep))
        c.eq("SDK:跑完的執行被重新啟動,不重做也不重複收費",
             (proc.returncode, len(rows), events["page-audited"], events["ai-crawler-check"]),
             (0, 2, 2, 1))

    proc, rows, raws, events = run_built_actor(out, {"urls": []})
    c.eq("SDK:輸入不合法時以失敗結束、沒有輸出", (proc.returncode != 0, rows), (True, []))
    c.true("SDK:失敗訊息點名欄位", "urls" in proc.stderr + proc.stdout)


def check_build(c: Checker) -> None:
    b = load_build()
    ai, fd, ar = load("actor_input"), load("findings"), load("actor_run")
    skill = ROOT / "skills" / "aeo-technical-audit"
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "technical-audit"
        files = b.build(out)
        c.eq("回傳的清單已排序且不重複", files, sorted(set(files)))
        c.eq("清單就是磁碟上的檔案", files,
             sorted(p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()))
        for rel in [".actor/actor.json", ".actor/input_schema.json", ".actor/dataset_schema.json",
                    "Dockerfile", "requirements.txt", "README.md", "LICENSE", "data/ai-bots.json",
                    "src/main.py", "src/actor_run.py", "src/runner.py", "src/netguard.py",
                    "src/egress_proxy.py", "src/audit.py", "src/render_probe.py"]:
            c.true(f"含 {rel}", rel in files)
        c.eq("不含 skill 的 audit_extras.py、快取與本機執行的殘留",
             [f for f in files if f.endswith("audit_extras.py") or "__pycache__" in f
              or f.endswith(".pyc") or f.startswith("storage/") or ".DS_Store" in f], [])
        for rel, src in [("src/audit.py", skill / "scripts" / "audit.py"),
                         ("src/render_probe.py", skill / "scripts" / "render_probe.py"),
                         ("data/ai-bots.json", skill / "data" / "ai-bots.json"),
                         ("LICENSE", ROOT / "LICENSE")]:
            c.eq(f"{rel} 與原檔位元組相同", (out / rel).read_bytes(), src.read_bytes())

        actor = json.loads((out / ".actor" / "actor.json").read_text(encoding="utf-8"))
        schema = json.loads((out / ".actor" / "input_schema.json").read_text(encoding="utf-8"))
        dataset = json.loads((out / ".actor" / "dataset_schema.json").read_text(encoding="utf-8"))
        c.eq("actor.json 的規格版本、名稱與標題",
             (actor["actorSpecification"], actor["name"], actor["title"]),
             (1, "seo-audit-ai-crawler-check", "Website SEO Audit & Live AI Crawler Check"))
        # Apify 的建議長度:標題 40 到 50 個字元,說明最多 300 個字元。
        c.true("標題長度在 40 到 50 個字元之間", 40 <= len(actor["title"]) <= 50)
        c.true("說明不超過 300 個字元", 0 < len(actor["description"]) <= 300)
        c.eq("輸入表單的標題和 Actor 標題一致", schema["title"], actor["title"])
        c.true("版本格式是 數字.數字", re.fullmatch(r"\d+\.\d+", actor["version"]))
        c.true("actor.json 指向的設定檔存在",
               (out / ".actor" / actor["input"]).is_file()
               and (out / ".actor" / actor["output"]).is_file()
               and (out / ".actor" / actor["storages"]["dataset"]).is_file())
        c.true("記憶體下限不超過上限", actor["minMemoryMbytes"] <= actor["maxMemoryMbytes"])
        c.true("預設記憶體落在上下限之間",
               actor["minMemoryMbytes"] <= actor["defaultMemoryMbytes"] <= actor["maxMemoryMbytes"])
        c.false("actor.json 的說明是英文", CJK_RE.search(json.dumps(actor, ensure_ascii=False)))

        # 沒有輸出結構檔的 Actor 不會出現在 Apify Store 的搜尋結果裡。
        output = json.loads((out / ".actor" / actor["output"]).read_text(encoding="utf-8"))
        c.eq("輸出結構的規格版本", output["actorOutputSchemaVersion"], 1)
        c.true("輸出結構有標題", output.get("title"))
        c.eq("每個輸出都有標題和連結樣板",
             [k for k, v in output["properties"].items()
              if not (v.get("title") and "{{links." in v.get("template", ""))], [])
        c.true("輸出結構指到預設資料集",
               any(v["template"] == "{{links.apiDefaultDatasetUrl}}/items"
                   for v in output["properties"].values()))
        c.false("輸出結構是英文", CJK_RE.search(json.dumps(output, ensure_ascii=False)))

        props = schema["properties"]
        c.eq("輸入欄位", set(props), {"urls", "maxPagesPerSite", "checkAiCrawlers",
                                    "probeConfirmations", "renderCheck", "timeoutSecs"})
        c.eq("schemaVersion 與必填欄位", (schema["schemaVersion"], schema["required"]),
             (1, ["urls"]))
        for field, (low, high, default) in ai.LIMITS.items():
            c.eq(f"{field} 的型別、範圍與預設值",
                 tuple(props[field].get(k) for k in ("type", "minimum", "maximum", "default")),
                 ("integer", low, high, default))
        for field, default in ai.FLAGS.items():
            c.eq(f"{field} 的型別與預設值", (props[field].get("type"), props[field].get("default")),
                 ("boolean", default))
        c.eq("urls 的型別與數量上限",
             tuple(props["urls"].get(k) for k in ("type", "editor", "minItems", "maxItems")),
             ("array", "stringList", 1, ai.MAX_URLS))
        c.eq("每個欄位都有標題與說明",
             [k for k, v in props.items() if not (v.get("title") and v.get("description"))], [])
        c.false("輸入表單是英文", CJK_RE.search(json.dumps(schema, ensure_ascii=False)))
        defaults = {k: v["default"] for k, v in props.items() if "default" in v}
        cfg = ai.normalise_input({**defaults, "urls": props["urls"]["prefill"]})
        c.eq("表單的預設值通過輸入驗證", len(cfg["urls"]), 1)

        c.eq("資料集設定的規格版本", dataset["actorSpecification"], 1)
        c.true("至少有一個檢視", dataset["views"])
        for name, view in dataset["views"].items():
            fields = view["transformation"]["fields"]
            c.eq(f"檢視 {name} 只用輸出列有的欄位",
                 [f for f in fields if f not in fd.ROW_KEYS], [])
            c.eq(f"檢視 {name} 的欄位設定都在欄位清單裡",
                 [k for k in view["display"]["properties"] if k not in fields], [])

        readme = (out / "README.md").read_text(encoding="utf-8")
        low = readme.lower()
        c.false("README 沒有中日韓文字", CJK_RE.search(readme))
        c.eq("README 不含保證或合規的字眼", [w for w in FORBIDDEN if w in low], [])
        c.true("README 說明兩個計費事件", ar.PAGE_EVENT in readme and ar.SITE_EVENT in readme)
        c.true("README 說明資料中心 IP 的限制", "data-center ip" in low or "datacenter ip" in low)
        c.eq("README 提到每一個輸入欄位", [k for k in props if k not in readme], [])
        c.eq("README 提到每一項檢查",
             [k for k in [*fd.PAGE_CHECKS, *fd.SITE_CHECKS] if k not in readme], [])
        # Apify 的上架條款禁止在說明頁連到平台以外的產品或服務。範例網址不算。
        hosts = {h.lower() for h in re.findall(r"https?://([A-Za-z0-9.-]+)", readme)}
        c.eq("README 沒有連到站外", sorted(h for h in hosts if h != "example.com"), [])
        c.false("README 不用一級標題(Apify 拿 Actor 名稱當一級標題)",
                re.search(r"^# ", readme, re.M))

        uses_sdk = sorted(f for f in files if f.endswith(".py") and re.search(
            r"^\s*(?:import apify|from apify)\b", (out / f).read_text(encoding="utf-8"), re.M))
        c.eq("只有 main.py 用到 Apify SDK", uses_sdk, ["src/main.py"])

        reqs = (out / "requirements.txt").read_text(encoding="utf-8")
        c.eq("requirements 列出執行需要的套件",
             [d for d in ("apify", "httpx", "protego", "beautifulsoup4")
              if not re.search(rf"^{d}\b", reqs, re.M)], [])
        c.false("requirements 不重裝 playwright(映像檔內建的版本才對得上瀏覽器)",
                re.search(r"^playwright\b", reqs, re.M))
        docker = (out / "Dockerfile").read_text(encoding="utf-8")
        c.true("基底映像是釘住版本的 Playwright Python 映像", re.search(
            r"^FROM apify/actor-python-playwright:3\.\d+-\d+\.\d+\.\d+\s*$", docker, re.M))
        c.true("進入點是 src/main.py", re.search(r'^CMD .*src/main\.py', docker, re.M))

        # 可重現,而且重新組裝會清掉上一次的殘留
        again = Path(tmp) / "again"
        c.eq("兩次組裝的檔案清單相同", b.build(again), files)
        c.eq("兩次組裝的內容相同", tree_digest(again, files), tree_digest(out, files))
        (out / "src" / "stale.py").write_text("x = 1\n", encoding="utf-8")
        b.build(out)
        c.false("重新組裝清掉殘留的檔案", (out / "src" / "stale.py").exists())
        # 輸出位置不能是原始碼所在的資料夾,也不能包住它:組裝前會先清空輸出位置
        for bad in (b.ACTOR, b.ACTOR / "src", b.ROOT, b.ROOT.parent, b.ROOT / "skills"):
            c.raises_as(f"拒絕輸出到 {bad.name or bad}", b.BuildError, b.check_destination, bad)
        c.eq("暫存資料夾可以", b.check_destination(Path(tmp) / "fresh"), None)
        c.eq("repo 裡的 dist/ 可以",
             b.check_destination(b.ROOT / "dist" / "apify" / "technical-audit"), None)
        # 不刪不是自己產生的資料夾
        other = Path(tmp) / "other"
        other.mkdir()
        (other / "keep.txt").write_text("mine", encoding="utf-8")
        c.raises_as("拒絕覆蓋不是組裝產物的資料夾", b.BuildError, b.build, other)
        c.eq("原有的檔案還在", (other / "keep.txt").read_text(encoding="utf-8"), "mine")

        cli = subprocess.run([sys.executable, str(ROOT / "apify" / "build.py"), "-o",
                              str(Path(tmp) / "cli")], capture_output=True, text=True)
        c.eq("CLI 組裝成功", (cli.returncode, (Path(tmp) / "cli" / "src" / "main.py").is_file()),
             (0, True))

        # 組裝出來的資料夾自己能跑,不靠 repo 裡的 skill
        try:
            srv = ThreadingHTTPServer(("127.0.0.1", 0), make_site_handler())
        except PermissionError as exc:
            c.true(f"無法綁定本機連接埠({exc});這一段需要在沙箱外執行", False)
            return
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        try:
            proc = subprocess.run(
                ["uv", "run", "--script", str(out / "src" / "runner.py"), f"{base}/index.html",
                 "--no-ai-check", "--no-render", "--allow-host", "127.0.0.1"],
                capture_output=True, text=True, timeout=600)
            rows = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
            c.eq("組裝後的 runner 可以獨立執行", (proc.returncode, len(rows)), (0, 1))
            if proc.returncode != 0:
                c.true("stderr:" + proc.stderr[-500:], False)
            c.true("而且稽核有結果", rows and rows[0]["error"] is None and rows[0]["title"])
            if "--with-apify" in sys.argv:
                check_apify_run(c, out, base)
        finally:
            srv.shutdown()


# --------------------------------------------------------------------------
# 整體審查之後補的檢查
# --------------------------------------------------------------------------

def check_same_page(c: Checker) -> None:
    m = load("onpage")

    def same(a: str, b: str) -> bool:
        return m.comparable(a) == m.comparable(b)

    c.true("非 ASCII 路徑:原樣與百分比編碼是同一頁",
           same("https://example.com/產品/", "https://example.com/%E7%94%A2%E5%93%81/"))
    c.true("百分比編碼的大小寫不影響",
           same("https://example.com/%e7%94%a2", "https://example.com/%E7%94%A2"))
    c.true("不需要編碼的字元編了也一樣",
           same("https://example.com/%7Euser", "https://example.com/~user"))
    c.true("中文網域與它的 punycode 是同一個主機",
           same("https://中文.tw/", "https://xn--fiq228c.tw/"))
    c.true("ß 的網域與它的 punycode 是同一個主機",
           same("https://straße.example/", "https://xn--strae-oqa.example/"))
    c.false("ß 與 ss 是兩個網域", same("https://straße.example/", "https://strasse.example/"))
    c.false("路徑大小寫仍然視為不同頁", same("https://example.com/A", "https://example.com/a"))
    c.false("編碼過的斜線不是路徑分隔",
            same("https://example.com/a%2Fb", "https://example.com/a/b"))
    c.true("查詢字串的非 ASCII 字元同樣處理",
           same("https://example.com/s?q=茶", "https://example.com/s?q=%E8%8C%B6"))
    c.false("查詢字串不同就是不同頁",
            same("https://example.com/s?q=a", "https://example.com/s?q=b"))

    served = "https://shop.example/%E7%94%A2%E5%93%81/%E8%97%8D%E8%89%B2"
    r = analyze(m, page('<link rel="canonical" href="https://shop.example/產品/藍色">'),
                url=served)
    c.eq("中文路徑的 canonical 指向自己", r["canonical_status"], "self")
    r = analyze(m, page('<link rel="canonical" href="/%e7%94%a2%e5%93%81/%e8%97%8d%e8%89%b2">'),
                url=served)
    c.eq("小寫百分比編碼的 canonical 指向自己", r["canonical_status"], "self")
    r = analyze(m, page('<link rel="alternate" hreflang="zh-TW" '
                        'href="https://shop.example/產品/藍色">'), url=served)
    c.eq("中文路徑的 hreflang 自我參照", r["hreflang_self_reference"], True)

    # 寫壞的網址不能讓整頁的量測失敗。
    bad = attempt(c, "壞掉的 canonical", lambda: analyze(
        m, page('<link rel="canonical" href="https://[domain]/page">')), {})
    c.eq("壞掉的 canonical:判為沒有指向自己", bad.get("canonical_status"), "other")
    c.true("壞掉的值原樣留在結果裡", "[domain]" in (bad.get("canonical") or ""))
    hl = attempt(c, "壞掉的 hreflang", lambda: analyze(
        m, page('<link rel="alternate" hreflang="en" href="https://[x]/en">')), {})
    c.eq("壞掉的 hreflang:不算自我參照", hl.get("hreflang_self_reference"), False)
    hdr = attempt(c, "壞掉的 Link 標頭", lambda: analyze(
        m, page(), headers=[("Link", '<https://[domain]/p>; rel="canonical"')]), {})
    c.eq("壞掉的 Link 標頭:判為沒有指向自己", hdr.get("canonical_status"), "other")


def check_findings_claims(c: Checker) -> None:
    m = load("findings")
    facts = analyze(load("onpage"), FULL_PAGE)

    def find(raw, check):
        row = m.build_row(PAGE_URL, raw, facts, SITEMAP_OK, is_site_entry=True,
                          render_requested=True, ai_check_requested=True)
        return next(f for f in row["findings"] if f["check"] == check)

    shell = {"main_chars": 40, "sentence_count": 1, "state": "empty", "likely_js_shell": True,
             "js_app_signals": ["#root"], "script_count": 9}
    gap = {"measured": True, "rendered_sentence_count": 40, "sentences_missing_from_static": 30,
           "sentence_coverage": 0.25}
    texts = [find(make_raw(static_content=shell), "content.static_main")["message"],
             find(make_raw(static_content={**shell, "main_chars": 300, "state": "thin"}),
                  "content.static_main")["message"],
             find(make_raw(render_gap=gap), "content.render_gap")["message"]]
    c.eq("三則結論都在講 JavaScript", ["JavaScript" in t for t in texts], [True, True, True])
    c.false("不說所有 AI 爬蟲都不執行 JavaScript",
            any(re.search(r"(?<!Most )AI crawlers do not run JavaScript", t) for t in texts))
    c.true("說的是多數", all("Most AI crawlers do not run JavaScript" in t for t in texts))

    def declared(status, error=None):
        return find(make_raw(robots_txt={"status": status, "error": error},
                             robots_txt_present=status == 200), "robots.declared")

    c.eq("robots.txt 伺服器錯誤:宣告層標為未量測", declared(503)["severity"], "not_measured")
    c.eq("robots.txt 連不上:宣告層標為未量測",
         declared(None, "ConnectTimeout")["severity"], "not_measured")
    c.eq("robots.txt 被限流:宣告層標為未量測", declared(429)["severity"], "not_measured")
    c.eq("沒有 robots.txt(404):沒有規則,通過", declared(404)["severity"], "pass")
    c.true("未量測的說明提到狀態碼", "503" in declared(503)["message"])
    c.false("讀不到時不說沒有任何 bot 被擋",
            "no AI crawler is disallowed" in declared(503)["message"])
    c.false("未量測的說明是英文", CJK_RE.search(declared(None, "逾時")["message"]))


FAKE_PROBE_STATUS = """
import json, sys
mode, url = sys.argv[1], sys.argv[2]
print(json.dumps({
    "http-403": {"main_text": "Access denied by the firewall.", "final_url": url, "status": 403},
    "http-200": {"main_text": "hello", "final_url": url, "status": 200},
    "no-status": {"main_text": "partly loaded", "final_url": url, "status": None},
    "error-page": {"main_text": "", "final_url": "chrome-error://chromewebdata/", "status": None},
    "blank": {"main_text": "", "final_url": "about:blank", "status": None},
}[mode]))
"""


def check_extras_main_document(c: Checker) -> None:
    m = load("actor_extras")
    with tempfile.TemporaryDirectory() as tmp:
        fake = Path(tmp) / "fake_probe.py"
        fake.write_text(FAKE_PROBE_STATUS, encoding="utf-8")

        def run(mode, **kw):
            return m.Extras([sys.executable, str(fake), mode], **kw).run_render_probe(
                "https://a.com/x", 12.0)

        c.eq("瀏覽器拿到 200:照常比對", run("http-200")["available"], True)
        denied = run("http-403")
        c.eq("瀏覽器拿到 403:不拿擋人的頁面去比對", denied["available"], False)
        c.true("原因點名狀態碼", "403" in denied.get("reason", ""))
        c.false("擋人的頁面沒有留在結果裡", "Access denied" in json.dumps(denied))
        c.eq("載入逾時但已經在頁面上:照常比對當下的內容", run("no-status")["available"], True)
        for mode in ("error-page", "blank"):
            r = run(mode)
            c.eq(f"{mode}:瀏覽器沒有停在網頁上,不比對", r["available"], False)
            c.true(f"{mode}:原因是英文", r.get("reason") and not CJK_RE.search(r["reason"]))
        blocked = run("error-page", proxy=FakeProxy(blocked={"a.com"}))
        c.true("是代理擋下主文件時,原因是位址不公開", "non-public" in blocked.get("reason", ""))


NET_PROBE = r'''
import json, sys, time
src, base = sys.argv[1], sys.argv[2]
sys.path.insert(0, src)
import httpx
import runner          # 先載入:它把 skill 的腳本目錄放進搜尋路徑,audit 才找得到
import actor_input, audit, egress_proxy, netguard, onpage

out = {}
port = base.rsplit(":", 1)[1]


def record(name, fn):
    try:
        out[name] = fn()
    except Exception as exc:
        out[name] = {"error": type(exc).__name__, "message": str(exc)[:200]}


def clients(guard):
    proxy = egress_proxy.EgressProxy(guard)
    net = runner.Net(guard, proxy)
    return net.Client, proxy.stop, net


def get(guard, url, timeout=5.0):
    Client, stop, _ = clients(guard)
    started = time.monotonic()
    try:
        with Client(timeout=timeout, follow_redirects=True) as c:
            try:
                r = c.get(url)
                return {"status": r.status_code, "bytes": len(r.content), "text": r.text[:300],
                        "url": str(r.url), "hops": len(r.history),
                        "secs": round(time.monotonic() - started, 2)}
            except Exception as exc:
                return {"error": type(exc).__name__, "message": str(exc)[:200],
                        "blocked": isinstance(exc, netguard.BlockedAddress),
                        "timeout": isinstance(exc, httpx.TimeoutException),
                        "secs": round(time.monotonic() - started, 2)}
    finally:
        stop()


def local():
    return netguard.Guard(allow_hosts=["127.0.0.1"])


def wire_host():
    calls = []

    def resolver(host):
        calls.append(host)
        return []
    result = get(netguard.Guard(resolver=resolver), "http://xn--strae-oqa.example/")
    return {"looked_up": sorted(set(calls)), **result}


class Rebinding:
    """第一次回答公開位址(請求前的檢查看到的),之後回答內部位址(連線時看到的)。"""
    allow_hosts = frozenset()

    def __init__(self):
        self.asked = 0

    def addresses(self, host):
        self.asked += 1
        if self.asked == 1:
            return ["93.184.216.34"]
        raise netguard.BlockedAddress(f"{host} resolves to a non-public address (10.0.0.5).")

    def check(self, host):
        self.addresses(host)


record("wire_host", wire_host)
record("pinned", lambda: get(
    netguard.Guard(allow_hosts=["pinned.example"], resolver=lambda host: ["127.0.0.1"]),
    f"http://pinned.example:{port}/index.html"))
record("rebinding_http", lambda: get(Rebinding(), "http://rebind.example/", timeout=3.0))
record("rebinding_https", lambda: get(Rebinding(), "https://rebind.example/", timeout=3.0))
record("escape", lambda: get(local(), base + "/escape"))
record("redirect", lambda: get(local(), base + "/moved"))
record("bomb", lambda: get(local(), base + "/bomb"))
record("gzip", lambda: get(local(), base + "/gz.html"))
record("zlib_deflate", lambda: get(local(), base + "/zlib-deflate.html"))
record("raw_deflate", lambda: get(local(), base + "/raw-deflate.html"))
record("accept_encoding", lambda: get(local(), base + "/echo-accept-encoding"))
record("drip", lambda: get(local(), base + "/drip", timeout=1.0))


def budget():
    Client, stop, net = clients(local())
    try:
        with Client(timeout=5.0) as c:
            net.budget.start(0.0)
            try:
                c.get(base + "/index.html")
                first = "no error"
            except Exception as exc:
                first = type(exc).__name__
            tripped = net.budget.tripped
            net.budget.start(1.0)
            started = time.monotonic()
            try:
                c.get(base + "/drip")
                second = "no error"
            except Exception as exc:
                second = type(exc).__name__
            took = round(time.monotonic() - started, 2)
            net.budget.clear()
            return {"first": first, "tripped": tripped, "second": second, "second_secs": took,
                    "is_http_error": issubclass(runner.OverBudget, httpx.HTTPError),
                    "after_clear": c.get(base + "/index.html").status_code}
    finally:
        stop()


def replay():
    Client, stop, net = clients(local())
    browser = {"User-Agent": audit.BROWSER_UA}
    bot = {"User-Agent": "GPTBot" + audit.AUDIT_UA_SUFFIX}
    try:
        with Client(timeout=5.0, headers=browser) as a, Client(timeout=5.0, headers=browser) as b, \
                Client(timeout=5.0, headers=bot) as crawler:
            one = a.get(base + "/counter.html").text
            two = b.get(base + "/counter.html").text
            three = crawler.get(base + "/counter.html").text
            four = crawler.get(base + "/counter.html").text
            return {"same_for_browser": one == two,
                    "bot_fetches_again": len({one, three, four}) == 3}
    finally:
        stop()


def cfg(**over):
    made = actor_input.normalise_input(
        {"urls": [base + "/index.html"], "checkAiCrawlers": False, "renderCheck": False, **over},
        allow_private=True)
    made["allow_hosts"] = frozenset({"127.0.0.1"})
    return made


def resume():
    start = base + "/index.html"
    seen = {onpage.comparable(start), onpage.comparable(base + "/short.html")}
    sites = {base: onpage.comparable(start)}
    rows = list(runner.audit_site(start, cfg(maxPagesPerSite=4), seen=seen, sites=sites, done=2))
    return {"urls": [row["url"].replace(base, "") for row, _ in rows],
            "entry": [row["isSiteEntry"] for row, _ in rows],
            "errors": [bool(row["error"]) for row, _ in rows]}


def slow_probe():
    # 把時間額度調到一秒以內,不必真的等上幾分鐘。
    runner.PROBE_SECS_PER_REQUEST = 0.01
    runner.PAGE_AUDIT_TIMEOUTS = 0.1
    url = base + "/slow-for-bots.html"
    started = time.monotonic()
    rows = list(runner.audit_site(url, cfg(urls=[url], checkAiCrawlers=True,
                                           probeConfirmations=1, timeoutSecs=5)))
    row, raw = rows[0]
    return {"rows": len(rows), "error": row["error"], "raw_is_none": raw is None,
            "secs": round(time.monotonic() - started, 1)}


record("budget", budget)
record("replay", replay)
record("resume", resume)
record("slow_probe", slow_probe)
print(json.dumps(out))
'''


def run_net_probe(base: str):
    """在裝了 httpx 的環境裡直接操作 runner 的連線層,回報觀察到的結果。

    多裝一個 brotli:Apify SDK 會帶進這個套件,而它一裝上 httpx 就會多宣告一種
    沒有上限可控的壓縮格式。
    """
    with tempfile.TemporaryDirectory() as tmp:
        script = Path(tmp) / "net_probe.py"
        script.write_text(NET_PROBE, encoding="utf-8")
        proc = subprocess.run(
            ["uv", "run", "--no-project", "--quiet", "--with", "httpx", "--with", "protego",
             "--with", "beautifulsoup4", "--with", "brotli", "python", str(script), str(SRC), base],
            capture_output=True, text=True, timeout=600)
    lines = [line for line in proc.stdout.splitlines() if line.strip()]
    return proc, (json.loads(lines[-1]) if proc.returncode == 0 and lines else {})


def check_requests(c: Checker) -> None:
    try:
        srv = ThreadingHTTPServer(("127.0.0.1", 0), make_site_handler())
    except PermissionError as exc:
        c.true(f"無法綁定本機連接埠({exc});這一段需要在沙箱外執行", False)
        return
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        proc, got = run_net_probe(f"http://127.0.0.1:{srv.server_address[1]}")
    finally:
        srv.shutdown()
    c.eq("探測腳本執行成功", proc.returncode, 0)
    if proc.returncode != 0:
        c.true("stderr:" + proc.stderr[-600:], False)
        return

    def g(name: str) -> dict:
        value = got.get(name)
        return value if isinstance(value, dict) else {}

    # --- 連到哪裡 ---
    c.eq("位址檢查查的是實際送出的主機名稱", g("wire_host").get("looked_up"),
         ["xn--strae-oqa.example"])
    c.true("查不到位址的主機不連線", g("wire_host").get("blocked"))
    c.eq("連線連到檢查過的位址,不再另外解析名稱", g("pinned").get("status"), 200)
    c.true("檢查之後位址變成內部的(DNS rebinding):http 被擋下",
           g("rebinding_http").get("blocked"))
    c.true("檢查之後位址變成內部的(DNS rebinding):https 被擋下",
           g("rebinding_https").get("blocked"))
    c.true("轉址到內部位址在連線前擋下", g("escape").get("blocked"))
    redirect = g("redirect")
    c.eq("轉址照常跟隨", (redirect.get("status"), redirect.get("hops"),
                     str(redirect.get("url", "")).endswith("/index.html")), (200, 1, True))
    # --- 讀多少、等多久 ---
    c.eq("解壓縮後超過上限的回應被截斷", g("bomb").get("bytes"), 5_000_001)
    for name, label in (("gzip", "gzip"), ("zlib_deflate", "deflate(zlib 包裝)"),
                        ("raw_deflate", "deflate(不帶包裝)")):
        c.true(f"{label}的內容照常讀到", "壓縮過的頁面" in g(name).get("text", ""))
    c.eq("只宣告有上限可控的壓縮格式", g("accept_encoding").get("text"), "gzip, deflate")
    c.true("一點一點擠出來的回應在總時限內放棄",
           g("drip").get("timeout") and g("drip").get("secs", 99) < 6)
    budget = g("budget")
    c.eq("時間額度用完後不再發請求", (budget.get("first"), budget.get("tripped")),
         ("OverBudget", True))
    c.true("額度在請求途中用完也會停",
           budget.get("second") == "OverBudget" and budget.get("second_secs", 99) < 4)
    c.eq("額度用完不是 httpx 的錯誤(不會被當成爬蟲被擋)", budget.get("is_http_error"), False)
    c.eq("清掉額度後照常請求", budget.get("after_clear"), 200)
    c.eq("同一頁以瀏覽器身分只抓一次,bot 身分照常重抓",
         (g("replay").get("same_for_browser"), g("replay").get("bot_fetches_again")),
         (True, True))
    # --- 接著跑、跑太久 ---
    c.eq("中斷後接著跑:只做還沒輸出的頁面", got.get("resume"),
         {"urls": ["/csr.html", "/file.pdf"], "entry": [False, False], "errors": [False, True]})
    slow = g("slow_probe")
    c.eq("實測拖太久:輸出一列不計費的錯誤", (slow.get("rows"), slow.get("raw_is_none")), (1, True))
    c.true("錯誤說明是時間用完", "time allowed" in (slow.get("error") or ""))
    c.true("沒有等到全部請求做完", slow.get("secs", 99) < 8)


def make_dup_handler():
    """第二個 fixture 站:sitemap 裡有轉回首頁的網址、寫壞的 canonical,robots.txt 有一行寫壞的 Sitemap。"""
    hits: collections.Counter = collections.Counter()
    filler = "This page has enough plain sentences to count as real content. " * 12

    def html(title: str, head: str = "") -> bytes:
        return (f'<html lang="en"><head><title>{title}</title>{head}</head><body><main>'
                f"<h1>{title}</h1><p>{filler}</p></main></body></html>").encode()

    class DupHandler(BaseHTTPRequestHandler):
        def log_message(self, *args) -> None:
            pass

        def _send(self, status: int, ctype: str, body: bytes, **headers) -> None:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            for key, value in headers.items():
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            base = f"http://{self.headers.get('Host')}"
            path = self.path.split("?")[0]
            bot = "aeo-audit" in (self.headers.get("User-Agent") or "")
            hits[(path, "bot" if bot else "browser")] += 1
            if path == "/robots.txt":
                return self._send(200, "text/plain", (
                    "User-agent: *\nAllow: /\n"
                    "Sitemap: http://127.0.0.1:abc/broken.xml\n"
                    f"Sitemap: {base}/sitemap.xml\n").encode())
            if path == "/sitemap.xml":
                return self._send(200, "application/xml", urlset(
                    f"{base}/alias", f"{base}/a.html", f"{base}/bad-canonical.html",
                    f"{base}/b.html"))
            if path == "/alias":
                return self._send(302, "text/plain", b"", Location="/")
            if path == "/bad-canonical.html":
                return self._send(200, "text/html; charset=utf-8", html(
                    "Bad canonical", '<link rel="canonical" href="https://[domain]/page">'))
            if path in ("/", "/a.html", "/b.html", "/c.html"):
                return self._send(200, "text/html; charset=utf-8", html("Page " + path))
            return self._send(404, "text/plain", b"not found")

    return DupHandler, hits


def check_runner_sites(c: Checker) -> None:
    handler, hits = make_dup_handler()
    try:
        srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    except PermissionError as exc:
        c.true(f"無法綁定本機連接埠({exc});這一段需要在沙箱外執行", False)
        return
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    local = ["--allow-host", "127.0.0.1"]
    try:
        # --- sitemap 裡換了寫法的同一頁、寫壞的網址 ---
        proc, rows = run_cli([f"{base}/", "--max-pages", "4", "--no-ai-check", "--no-render",
                              *local])
        c.eq("執行成功", proc.returncode, 0)
        if proc.returncode != 0:
            c.true("stderr:" + proc.stderr[-500:], False)
        c.eq("轉回首頁的網址不算新的一頁,也不佔名額",
             [r["url"].replace(base, "") for r in rows],
             ["/", "/a.html", "/bad-canonical.html", "/b.html"])
        c.eq("robots.txt 裡寫壞的 Sitemap 與頁面裡寫壞的 canonical 都不讓稽核失敗",
             [r["error"] for r in rows], [None] * len(rows))
        broken = next((r for r in rows if r["url"].endswith("/bad-canonical.html")), None)
        c.eq("寫壞的 canonical 有一則結論", broken and severity_of(broken, "indexing.canonical"),
             "issue")
        c.eq("同一頁以瀏覽器身分只抓一次", hits[("/a.html", "browser")], 1)
        c.eq("robots.txt 每個網站只抓一次", hits[("/robots.txt", "browser")], 1)

        # --- 同一個網站列了好幾個網址 ---
        hits.clear()
        proc, rows = run_cli([f"{base}/", f"{base}/a.html", f"{base}/c.html", "--max-pages", "2",
                              "--confirm", "1", "--no-render", *local])
        c.eq("同站多個網址:執行成功", proc.returncode, 0)
        c.eq("已經稽核過的頁面不再出一列,沒稽核過的照出",
             [r["url"].replace(base, "") for r in rows], ["/", "/a.html", "/c.html"])
        c.eq("同一個網站只有一個第一頁", [r["isSiteEntry"] for r in rows], [True, False, False])
        c.eq("AI 爬蟲實測的結論只出現一次",
             sum(1 for r in rows for f in r["findings"] if f["check"] == "site.ai_crawlers_live"),
             1)
        c.eq("只對第一頁發出 AI 爬蟲的請求",
             sorted({path for (path, kind) in hits if kind == "bot"}), ["/"])
    finally:
        srv.shutdown()


def check_actor_restart(c: Checker) -> None:
    m = load("actor_run")

    def run(actor, raw_input, site, **kw):
        return asyncio.run(m.run(actor, raw_input, audit_site=site, **kw))

    both = {"urls": [A_URL, B_URL], "maxPagesPerSite": 3}
    script = {A_URL: ["ok", "ok", "ok"], B_URL: ["ok", "error"]}

    # --- 一次跑完的對照組 ---
    whole = FakeActor(FakeManager(PRICES))
    site = FakeSite(script)
    whole_summary = run(whole, both, site)
    c.eq("整次執行共用同一份已稽核清單", len(set(site.shared)), 1)
    c.false("而且真的有傳", site.shared[0] == (id(None), id(None)))

    # --- 第三列寫入的瞬間容器被收走,然後同一次執行被重新啟動 ---
    actor = FakeActor(FakeManager(PRICES), kill_at=2)
    died = False
    try:
        run(actor, both, FakeSite(script))
    except Killed:
        died = True
    c.eq("第一次執行在第三列之前中斷", (died, len(actor.pushed)), (True, 2))
    actor.kill_at = None
    second = FakeSite(script)
    summary = attempt(c, "重新啟動後的執行", lambda: run(actor, both, second))
    c.eq("重新啟動後輸出的列和一次跑完的一樣,沒有重複",
         [d["url"] for d, _ in actor.pushed], [d["url"] for d, _ in whole.pushed])
    c.eq("每一頁只收一次", actor.manager.counts["page-audited"], 4)
    c.eq("每個網站的實測只收一次", actor.manager.counts["ai-crawler-check"], 2)
    c.eq("沒有重做已經輸出的頁面", second.audits, [f"{A_URL}p2", B_URL])
    c.eq("從中斷的網站接著跑,並告知已經輸出幾列",
         list(zip(second.started, second.resumed)), [(A_URL, 2), (B_URL, 0)])
    c.true("已稽核清單跟著回來",
           bool(second.seen_at_start) and {A_URL, f"{A_URL}p1"} <= second.seen_at_start[0])
    c.eq("原始結果的編號接著往下", sorted(k for k in actor.values if k.startswith("raw-")),
         ["raw-0000", "raw-0001", "raw-0002", "raw-0003"])
    c.eq("總計涵蓋中斷前後", summary, whole_summary)

    # --- 已經跑完的執行又被啟動 ---
    third = FakeSite(script)
    again = attempt(c, "跑完之後再啟動", lambda: run(actor, both, third))
    c.eq("跑完之後再啟動:不再稽核、不再輸出、不再收費",
         (third.audits, len(actor.pushed), actor.manager.counts["page-audited"]), ([], 5, 4))
    c.eq("總計不變", again, whole_summary)

    # --- 輸入換了就不是同一件事 ---
    other = FakeSite({B_URL: ["ok"]})
    attempt(c, "換了輸入的執行", lambda: run(actor, {"urls": [B_URL]}, other))
    c.eq("輸入不同時不沿用舊進度", other.audits, [B_URL])

    # --- 寫不進去的一列 ---
    actor = FakeActor(FakeManager(PRICES), fail_push_for={A_URL})
    site = FakeSite({A_URL: ["ok"], B_URL: ["ok"]})
    log = io.StringIO()
    with contextlib.redirect_stderr(log):
        summary = attempt(c, "有一列寫不進去的執行",
                          lambda: run(actor, {"urls": [A_URL, B_URL]}, site), {})
    c.eq("一列寫不進去:記成失敗,下一個網站照常", summary,
         {"audited": 1, "failed": 1, "stopped_at_limit": False})
    c.eq("改寫一列不計費的錯誤",
         [(d["url"], bool(d["error"]), event) for d, event in actor.pushed],
         [(A_URL, True, None), (B_URL, False, "page-audited")])
    c.eq("沒寫進去的那一列不收實測的費用", actor.charges, ["ai-crawler-check"])
    c.true("原因寫進記錄", "storage down" in log.getvalue())

    # --- 先有結果列,才收實測的費用 ---
    actor = FakeActor(FakeManager(PRICES))
    run(actor, {"urls": [A_URL]}, FakeSite({A_URL: ["ok"]}))
    c.eq("先寫入結果列,再收實測的費用", actor.ops,
         [("push", A_URL), ("charge", "ai-crawler-check")])

    # --- 頁面資料裡有編不成 UTF-8 的字元 ---
    actor = FakeActor(FakeManager(PRICES))
    summary = attempt(c, "有壞字元的執行", lambda: run(
        actor, {"urls": [A_URL]}, FakeSite({A_URL: ["surrogate"]})), {})
    c.eq("壞字元的頁面照常輸出", summary, {"audited": 1, "failed": 0, "stopped_at_limit": False})

    def encodable(value) -> bool:
        try:
            json.dumps(value, ensure_ascii=False).encode("utf-8")
            return True
        except UnicodeEncodeError:
            return False

    c.true("輸出的列編得成 UTF-8", bool(actor.pushed) and encodable(actor.pushed[0][0]))
    c.true("標題其餘的字還在",
           bool(actor.pushed) and "half an emoji" in actor.pushed[0][0].get("title", ""))

    # --- 平台上忘了給頁面事件定價:寧可不做,也不要白做 ---
    actor = FakeActor(FakeManager({"ai-crawler-check": "0.05"}))
    site = FakeSite({A_URL: ["ok"]})
    summary = attempt(c, "頁面事件沒有定價的執行",
                      lambda: run(actor, {"urls": [A_URL]}, site, at_home=True), "中斷")
    c.eq("平台上頁面事件沒有定價:不開始", (summary, site.started), (None, []))
    c.true("失敗訊息點名事件", bool(actor.failed) and "page-audited" in actor.failed)
    actor = FakeActor(FakeManager({}, ppe=False))
    summary = attempt(c, "不是按事件計費的執行", lambda: run(
        actor, {"urls": [A_URL]}, FakeSite({A_URL: ["ok"]}), at_home=True), {})
    c.eq("平台上不是按事件計費:不檢查定價", summary and summary.get("audited"), 1)
    actor = FakeActor(FakeManager({}))
    summary = run(actor, {"urls": [A_URL]}, FakeSite({A_URL: ["ok"]}))
    c.eq("不在平台上:不檢查定價", summary["audited"], 1)


def check_build_hygiene(c: Checker) -> None:
    b = load_build()
    lines = [line.strip() for line in (ACTOR / "requirements.txt").read_text(
        encoding="utf-8").splitlines() if line.strip() and not line.lstrip().startswith("#")]
    c.eq("每個套件都釘在單一版本",
         [line for line in lines
          if not re.fullmatch(r"[A-Za-z0-9_.-]+==[0-9][0-9A-Za-z.]*", line)], [])

    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp) / "actor"
        shutil.copytree(ACTOR, source)
        (source / ".env").write_text("APIFY_TOKEN=not-a-real-token\n", encoding="utf-8")
        (source / ".env.local").write_text("X=1\n", encoding="utf-8")
        (source / "src" / ".secret").write_text("x\n", encoding="utf-8")
        (source / ".git").mkdir()
        (source / ".git" / "config").write_text("x\n", encoding="utf-8")
        original, b.ACTOR = b.ACTOR, source
        try:
            files = b.build(Path(tmp) / "out")
        finally:
            b.ACTOR = original
        c.eq("隱藏檔(例如放了金鑰的 .env)不進上傳資料夾",
             [f for f in files
              if any(part.startswith(".") and part != ".actor" for part in f.split("/"))], [])
        c.true(".actor 的設定檔照常組裝", ".actor/actor.json" in files)


def check_render_main_document(c: Checker) -> None:
    if "--with-render" not in sys.argv:
        return
    try:
        srv = ThreadingHTTPServer(("127.0.0.1", 0), make_site_handler())
    except PermissionError as exc:
        c.true(f"無法綁定本機連接埠({exc});這一段需要在沙箱外執行", False)
        return
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    ng, px, ex = load("netguard"), load("egress_proxy"), load("actor_extras")
    command = ["uv", "run", "--script",
               str(ROOT / "skills" / "aeo-technical-audit" / "scripts" / "render_probe.py")]

    def render(url, allow=("127.0.0.1",), timeout=10.0):
        proxy = px.EgressProxy(ng.Guard(allow_hosts=allow))
        try:
            return ex.Extras(command, proxy=proxy).run_render_probe(url, timeout)
        finally:
            proxy.stop()

    try:
        plain = ex.Extras(command).run_render_probe(f"{base}/csr.html", 15.0)
        c.eq("探測回報主文件的狀態碼", plain.get("status"), 200)
        missing = render(f"{base}/no-such-page.html")
        c.eq("瀏覽器拿到 404:不拿錯誤頁去比對", missing["available"], False)
        c.true("原因點名狀態碼", "404" in missing.get("reason", ""))
        refused = render("https://10.255.255.7/", timeout=8.0)
        c.eq("HTTPS 的主文件被代理擋下:不當成一張空白頁", refused["available"], False)
        c.true("原因是位址不公開", "non-public" in refused.get("reason", ""))

        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
            udp.bind(("127.0.0.1", 0))
            udp.settimeout(0.5)
            result = render(f"{base}/webtransport.html?port={udp.getsockname()[1]}")
            try:
                udp.recvfrom(2048)
                leaked = True
            except OSError:
                leaked = False
        c.false("經代理時 WebTransport(QUIC)沒有 UDP 封包繞過代理", leaked)
        print("    (WebTransport 在這個瀏覽器裡是 "
              + str(result.get("main_text", "")).strip()[:40] + ")")
    finally:
        srv.shutdown()


def check_dataset_fields(c: Checker) -> None:
    """資料集的欄位定義要對得上程式真的寫出去的每一列。排在最後,前面各段產生的列都驗得到。"""
    fd, onpage = load("findings"), load("onpage")
    dataset = json.loads((ACTOR / ".actor" / "dataset_schema.json").read_text(encoding="utf-8"))
    fields = dataset["fields"]
    props = fields.get("properties") or {}
    c.eq("欄位定義是一個物件", fields.get("type"), "object")
    c.true("$schema 不是省略就是 draft-07 的固定值(Apify 只收這一個)",
           fields.get("$schema", "http://json-schema.org/draft-07/schema#")
           == "http://json-schema.org/draft-07/schema#")
    c.eq("欄位定義和輸出列的欄位一一對應", sorted(props), sorted(fd.ROW_KEYS))
    c.eq("每個欄位都有型別和說明",
         [k for k, v in props.items() if not (v.get("type") and v.get("description"))], [])
    # 必填和禁止多餘欄位都會讓平台拒收資料:錯誤列大多是空值,以後加欄位也不該卡住。
    c.false("沒有必填欄位", fields.get("required"))
    c.true("允許定義以外的欄位", fields.get("additionalProperties", True))
    c.false("欄位說明是英文", CJK_RE.search(json.dumps(fields, ensure_ascii=False)))

    facts = analyze(onpage, FULL_PAGE)
    own = [
        fd.error_row(PAGE_URL, "The page returned HTTP 404.", http_status=404),
        fd.error_row(PAGE_URL, "The request timed out."),
        fd.build_row(PAGE_URL, make_raw(), facts, SITEMAP_OK, is_site_entry=True,
                     render_requested=True, ai_check_requested=True),
        fd.build_row(PAGE_URL, make_raw(), facts, None, is_site_entry=False,
                     render_requested=False, ai_check_requested=False),
        fd.build_row(PAGE_URL, make_raw(), None, None, is_site_entry=True,
                     render_requested=True, ai_check_requested=False),
    ]
    c.eq("壞掉的型別驗得出來(這個檢查本身有作用)",
         len(schema_errors({**own[0], "httpStatus": "404", "findings": [{"check": 1}]}, fields)), 2)
    rows = [json.loads(json.dumps(row)) for row in [*own, *SEEN_ROWS]]
    broken = sorted({err for row in rows for err in schema_errors(row, fields)})
    c.eq(f"{len(rows)} 列輸出都符合欄位定義", broken[:12], [])


SECTIONS = [
    ("輸入驗證", check_input),
    ("頁面 SEO 量測", check_onpage),
    ("sitemap 取頁", check_sitemap),
    ("英文結論", check_findings),
    ("請求前的位址檢查", check_netguard),
    ("對外連線的過濾代理", check_proxy),
    ("渲染探測的包裝", check_extras),
    ("執行流程", check_runner),
    ("計費與執行控制", check_actor_run),
    ("組裝", check_build),
    ("同一頁的不同寫法", check_same_page),
    ("結論不超出量測", check_findings_claims),
    ("渲染時主文件的狀態", check_extras_main_document),
    ("請求的落點與上限", check_requests),
    ("同一頁只稽核一次", check_runner_sites),
    ("重新啟動與寫入失敗", check_actor_restart),
    ("組裝的內容物", check_build_hygiene),
    ("渲染時主文件的狀態(真的瀏覽器)", check_render_main_document),
    ("輸出列符合資料集欄位定義", check_dataset_fields),
]


def main() -> int:
    c = Checker()
    only = [arg.split("=", 1)[1] for arg in sys.argv[1:] if arg.startswith("--only=")]
    for title, fn in SECTIONS:
        if only and not any(part in title for part in only):
            continue
        before = len(c.failed)
        try:
            fn(c)
        except Exception as exc:  # noqa: BLE001  整段跑不起來也算失敗,不能安靜略過
            c.failed.append(f"[{title}] 執行中斷:{type(exc).__name__}: {exc}")
        state = "ok" if len(c.failed) == before else "FAIL"
        print(f"  [{state}] {title}")
    for f in c.failed:
        print(f"  FAIL  {f}")
    print(f"通過 {c.passed} 項" + (f",失敗 {len(c.failed)} 項" if c.failed else ""))
    if c.failed:
        return 1
    print("全部通過")
    return 0


if __name__ == "__main__":
    sys.exit(main())
