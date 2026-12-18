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
import json
import re
import sys

from bs4 import BeautifulSoup

BROWSER_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)

# 走代理時在每個 frame 載入前執行:把 WebRTC 的進入點拿掉。Chromium 的旗標已經擋住
# 不經代理的 UDP,這是第二層,免得哪一版的旗標行為變了沒人發現。
NO_WEBRTC = """
for (const name of ['RTCPeerConnection', 'webkitRTCPeerConnection', 'RTCDataChannel']) {
  try { Object.defineProperty(window, name, {value: undefined, writable: false, configurable: false}); }
  catch (e) {}
}
"""

BOILERPLATE_TAGS = ["script", "style", "noscript", "nav", "header", "footer", "aside", "form", "svg"]


def main_text(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(BOILERPLATE_TAGS):
        tag.decompose()
    node = soup.find("main") or soup.find("article") or soup.body or soup
    return re.sub(r"\s+", " ", node.get_text(" ")).strip()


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
    ap.add_argument("--proxy", metavar="URL",
                    help="讓瀏覽器的所有連線經過這個 HTTP 代理,連本機位址也不例外")
    args = ap.parse_args()

    if args.install:
        return install_browser()
    if not args.url:
        ap.error("需要提供 url,或使用 --install 安裝瀏覽器")

    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        try:
            # 拿這支腳本稽核別人給的網址時,頁面上的 JavaScript 可以叫瀏覽器去連內部位址。
            # 要擋就得擋在網路層,所以只提供「全部走代理」這一個開關,過濾交給代理做。
            # Chromium 預設不讓 localhost 與 169.254/16 走代理,<-loopback> 取消這個例外。
            proxy = {"server": args.proxy, "bypass": "<-loopback>"} if args.proxy else None
            # WebRTC 的 UDP 不經過 HTTP 代理,走代理時要另外關掉,不然過濾有洞。
            flags = (["--force-webrtc-ip-handling-policy=disable_non_proxied_udp"]
                     if args.proxy else [])
            browser = p.chromium.launch(headless=True, proxy=proxy, args=flags)
        except Exception as exc:
            head = str(exc).splitlines()[0]
            print(json.dumps({
                "error": "Chromium 尚未安裝。請執行 "
                         "`uv run --script render_probe.py --install`(約 150MB,只需一次)。"
                         f" 原始訊息: {head}"}, ensure_ascii=False), file=sys.stderr)
            return 2

        page = browser.new_page(user_agent=BROWSER_UA, viewport={"width": 1280, "height": 900})
        if args.proxy:
            page.add_init_script(NO_WEBRTC)
        ms = args.timeout * 1000
        notes = []

        # 不用 networkidle:帶分析追蹤、長輪詢或廣告的網站永遠達不到 idle,
        # 那會讓相當比例的真實站點量測失敗。改成分段等待,並且——關鍵——
        # 逾時後仍取回當下已渲染的 DOM。部分渲染結果遠比整個量測失敗有用。
        status = None
        try:
            response = page.goto(args.url, wait_until="domcontentloaded", timeout=ms)
            status = response.status if response is not None else None
        except Exception as exc:
            notes.append(f"導覽逾時,以當下 DOM 為準: {type(exc).__name__}")
        try:
            page.wait_for_load_state("load", timeout=min(ms, 10_000))
        except Exception:
            notes.append("load 事件未在時限內觸發")
        # 給前端框架 hydration 的時間;多數 SPA 在 DOMContentLoaded 後才注入內容
        page.wait_for_timeout(int(args.settle * 1000))

        html = page.content()
        final_url = page.url
        browser.close()

    print(json.dumps({
        "main_text": main_text(html),
        "rendered_html_bytes": len(html),
        "final_url": final_url,
        "status": status,
        "wait_strategy": f"domcontentloaded + load + settle {args.settle}s",
        "notes": notes,
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
