#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = ["playwright>=1.44", "beautifulsoup4>=4.12"]
# ///
"""Playwright 渲染探測 — 刻意獨立成一支腳本。

Playwright 是整套工具安裝阻力最大的相依:要下載瀏覽器二進位,
企業網路常擋,CI 也常炸。把它隔離出來,audit.py 就能在它失敗時
照常完成其餘檢測,只在報告上標明這一項跳過 — 這比整個工具跑不起來好得多。
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import re
import socket
import sys
from urllib.parse import urlparse

from bs4 import BeautifulSoup

BROWSER_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)

BOILERPLATE_TAGS = ["script", "style", "noscript", "nav", "header", "footer", "aside", "form", "svg"]


def main_text(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(BOILERPLATE_TAGS):
        tag.decompose()
    node = soup.find("main") or soup.find("article") or soup.body or soup
    return re.sub(r"\s+", " ", node.get_text(" ")).strip()


def resolves_public(host: str) -> bool:
    """host 解析出來的位址是否全部在公開網際網路上。查不到一律當作不是。"""
    try:
        infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
        ips = [ipaddress.ip_address(info[4][0].split("%")[0]) for info in infos]
    except (OSError, ValueError):
        return False
    return bool(ips) and all(ip.is_global and not ip.is_multicast for ip in ips)


def guard_public(page, allow_hosts: set[str]) -> dict:
    """--public-only:讓瀏覽器只碰公開位址。回傳的 dict 記錄主文件有沒有被帶去別處。

    預設不啟用。拿這支腳本稽核別人給的網址時(例如包成服務)才需要:頁面上的
    JavaScript 可以把瀏覽器導向內部位址,渲染出來的文字就會把內部頁面的內容帶出去。

    攔得住的是每一條請求鏈的第一個請求(子資源、fetch、JavaScript 發起的導覽)。
    攔不住的是伺服器端轉址:Playwright 只對第一個請求呼叫 handler,之後的轉址由
    瀏覽器自己跟。所以另外監聽 request 事件,主文件一旦被轉到非公開位址就記下來。
    那個請求已經送出去了,擋不回來,但內容不會被帶出去。

    主文件的導覽不論是被攔下還是漏接,呼叫端都要丟棄整份結果:導覽被攔下之後
    瀏覽器停在一張空白頁,拿它去和靜態 HTML 比,會量出「渲染後什麼都沒有」的假結論。
    """
    verdicts: dict[str, bool] = {}
    state = {"main_document_left": False}

    def allowed(url: str) -> bool:
        parts = urlparse(url)
        if parts.scheme not in ("http", "https", "ws", "wss"):
            return True  # data:、blob:、about: 不會離開瀏覽器
        host = (parts.hostname or "").lower()
        if host not in verdicts:
            verdicts[host] = host in allow_hosts or resolves_public(host)
        return verdicts[host]

    def on_route(route):
        request = route.request
        if allowed(request.url):
            route.continue_()
            return
        if request.is_navigation_request() and request.frame == page.main_frame:
            state["main_document_left"] = True
        route.abort("blockedbyclient")

    def on_request(request):
        if (request.redirected_from is not None and request.is_navigation_request()
                and request.frame == page.main_frame and not allowed(request.url)):
            state["main_document_left"] = True

    page.route("**/*", on_route)
    page.on("request", on_request)
    state["allowed"] = allowed
    return state


def install_browser() -> int:
    """下載 Chromium。獨立成一個明確的指令,使用者才知道該做什麼。

    Playwright 的套件與瀏覽器二進位是分開安裝的,這是新手最常卡住的地方,
    所以錯誤訊息必須指向一個真的能執行的指令。
    """
    import subprocess
    print("正在下載 Chromium(約 150MB,只需執行一次)...", file=sys.stderr)
    r = subprocess.run([sys.executable, "-m", "playwright", "install", "chromium"])
    return r.returncode


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("url", nargs="?")
    ap.add_argument("--timeout", type=float, default=25.0)
    ap.add_argument("--settle", type=float, default=2.5,
                    help="load 之後額外等待的秒數,供前端框架完成 hydration")
    ap.add_argument("--install", action="store_true",
                    help="下載 Chromium 瀏覽器,首次使用需執行一次")
    ap.add_argument("--public-only", action="store_true",
                    help="只讓瀏覽器連公開位址;稽核別人給的網址時使用(預設關閉)")
    ap.add_argument("--allow-host", action="append", default=[], metavar="HOST",
                    help="搭配 --public-only:額外放行的主機名稱,可重複")
    args = ap.parse_args()

    if args.install:
        return install_browser()
    if not args.url:
        ap.error("需要提供 url,或使用 --install 安裝瀏覽器")

    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        try:
            browser = p.chromium.launch(headless=True)
        except Exception as exc:
            head = str(exc).splitlines()[0]
            print(json.dumps({
                "error": "Chromium 尚未安裝。請執行 "
                         "`uv run --script render_probe.py --install`(約 150MB,只需一次)。"
                         f" 原始訊息: {head}"}, ensure_ascii=False), file=sys.stderr)
            return 2

        options = {"user_agent": BROWSER_UA, "viewport": {"width": 1280, "height": 900}}
        if args.public_only:
            # Service Worker 發出的請求不會經過 page.route
            options["service_workers"] = "block"
        page = browser.new_page(**options)
        guard = guard_public(page, set(args.allow_host)) if args.public_only else None
        ms = args.timeout * 1000
        notes = []

        # 不用 networkidle:帶分析追蹤、長輪詢或廣告的網站永遠達不到 idle,
        # 那會讓相當比例的真實站點量測失敗。改成分段等待,並且——關鍵——
        # 逾時後仍取回當下已渲染的 DOM。部分渲染結果遠比整個量測失敗有用。
        try:
            page.goto(args.url, wait_until="domcontentloaded", timeout=ms)
        except Exception as exc:
            notes.append(f"導覽逾時,以當下 DOM 為準: {type(exc).__name__}")
        try:
            page.wait_for_load_state("load", timeout=min(ms, 10_000))
        except Exception:
            notes.append("load 事件未在時限內觸發")
        # 給前端框架 hydration 的時間;多數 SPA 在 DOMContentLoaded 後才注入內容
        page.wait_for_timeout(int(args.settle * 1000))

        left = guard is not None and (guard["main_document_left"]
                                      or not guard["allowed"](page.url))
        html = "" if left else page.content()
        browser.close()

    if left:
        print(json.dumps({"error": "頁面把瀏覽器帶到非公開位址,已丟棄渲染結果。"},
                         ensure_ascii=False), file=sys.stderr)
        return 3

    print(json.dumps({
        "main_text": main_text(html),
        "rendered_html_bytes": len(html),
        "wait_strategy": f"domcontentloaded + load + settle {args.settle}s",
        "notes": notes,
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
