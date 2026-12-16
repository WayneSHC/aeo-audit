#!/usr/bin/env python3
"""Apify 技術稽核 Actor 的測試(僅用標準函式庫)。

Actor 把 aeo-technical-audit 的量測包成按次計費的服務,另外補上基本的頁面 SEO
檢查。這裡驗的是 Actor 自己的邏輯:輸入驗證、頁面 SEO 量測、sitemap 取頁、
量測結果對照成英文結論。量測本身由 tests/test_audit.py 守。

不打真實網站,也不需要 Apify 帳號或 SDK。
"""

from __future__ import annotations

import importlib
import json
import subprocess
import sys
import tempfile
import threading
from http.server import ThreadingHTTPServer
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


def load(name: str):
    if str(SRC) not in sys.path:
        sys.path.insert(0, str(SRC))
    return importlib.import_module(name)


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
        return m.build_row(PAGE_URL, raw if raw is not None else make_raw(),
                           healthy_facts if facts == "default" else facts, sitemap_info,
                           is_site_entry=entry, render_requested=render, ai_check_requested=ai)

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
        "broken.example.com": OSError("dns failure"),
        "junk.example.com": ["not-an-address"],
    })
    guard = m.Guard(resolver=resolver)

    c.eq("公開網域通過", guard.check("example.com"), None)
    c.eq("公開 IPv6 通過", guard.check("v6.example.com"), None)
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


# --------------------------------------------------------------------------
# 渲染探測的包裝
# --------------------------------------------------------------------------

FAKE_PROBE = """
import json, sys
mode = sys.argv[1]
if mode == "ok":
    print(json.dumps({"main_text": "hello", "rendered_html_bytes": 5, "argv": sys.argv[2:]}))
elif mode == "no-chromium":
    print(json.dumps({"error": "Chromium 尚未安裝。"}, ensure_ascii=False), file=sys.stderr)
    sys.exit(2)
elif mode == "crash":
    print("Traceback: 壞掉了", file=sys.stderr)
    sys.exit(1)
elif mode == "garbage":
    print("<html>not json</html>")
"""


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
        guarded = run("ok", public_only=True, allow_hosts=["127.0.0.1", "dev.test"])
        c.eq("啟用位址檢查時把旗標傳下去", guarded["argv"],
             ["https://a.com/x", "--timeout", "12.0", "--public-only",
              "--allow-host", "127.0.0.1", "--allow-host", "dev.test"])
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
            probe = ROOT / "skills" / "aeo-technical-audit" / "scripts" / "render_probe.py"

            def render(*flags, path="csr.html", timeout="15"):
                out = subprocess.run(["uv", "run", "--script", str(probe), f"{base}/{path}",
                                      "--timeout", timeout, *flags],
                                     capture_output=True, text=True, timeout=300)
                text = json.loads(out.stdout)["main_text"] if out.returncode == 0 else None
                return out.returncode, text

            guarded = ("--public-only", "--allow-host", "127.0.0.1")
            c.true("預設不檢查位址(skill 的行為不變)", render()[1])
            c.eq("--public-only 擋下本機位址,不回傳渲染結果", render("--public-only"), (3, None))
            c.true("--allow-host 放行指定主機", render(*guarded)[1])
            # 頁面上的 JavaScript 把瀏覽器導向內部位址:導覽被擋下,瀏覽器停在空白頁。
            # 拿空白頁去比會量出假的渲染落差,所以整份結果丟掉。
            c.eq("JavaScript 把主文件導向內部位址時丟棄結果",
                 render(*guarded, path="js-escape.html", timeout="8"), (3, None))
            # 伺服器端轉址由瀏覽器自己跟,攔不住請求,但整份結果要丟掉。
            c.eq("主文件被轉到內部位址時丟棄結果",
                 render(*guarded, path="escape", timeout="5"), (3, None))
    finally:
        srv.shutdown()


SECTIONS = [
    ("輸入驗證", check_input),
    ("頁面 SEO 量測", check_onpage),
    ("sitemap 取頁", check_sitemap),
    ("英文結論", check_findings),
    ("請求前的位址檢查", check_netguard),
    ("渲染探測的包裝", check_extras),
    ("執行流程", check_runner),
]


def main() -> int:
    c = Checker()
    for title, fn in SECTIONS:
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
