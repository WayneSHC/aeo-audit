#!/usr/bin/env python3
"""Apify 技術稽核 Actor 的測試(僅用標準函式庫)。

Actor 把 aeo-technical-audit 的量測包成按次計費的服務,另外補上基本的頁面 SEO
檢查。這裡驗的是 Actor 自己的邏輯:輸入驗證、頁面 SEO 量測、sitemap 取頁、
量測結果對照成英文結論。量測本身由 tests/test_audit.py 守。

不打真實網站,也不需要 Apify 帳號或 SDK。
"""

from __future__ import annotations

import importlib
import sys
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


SECTIONS = [
    ("輸入驗證", check_input),
    ("頁面 SEO 量測", check_onpage),
    ("sitemap 取頁", check_sitemap),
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
