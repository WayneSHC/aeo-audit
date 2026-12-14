#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = ["httpx>=0.27", "protego>=0.3", "beautifulsoup4>=4.12"]
# ///
"""AEO 技術稽核 — 確定性量測層。

設計原則:所有會變成報告數字的東西都在這裡,而且只在這裡。
模型負責解讀與敘述,不負責計算,這樣 skill 版與 CLI 版的數字才會一致,
也才有資格對外宣稱方法論可稽核。

輸出:單一 JSON 檔,交給 build_report.py 轉成 HTML。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup
from protego import Protego

HERE = Path(__file__).resolve().parent
BOTS_FILE = HERE.parent / "data" / "ai-bots.json"

# Agensi 版會把每支腳本單獨放進暫存檔執行,讀不到 data/。組裝時 agensi/build.py
# 會把下面這一行換成 data/ai-bots.json 的內容;在 repo 裡它永遠是 None,改讀檔案。
EMBEDDED_BOTS = None

# 選配量測放在同目錄的 audit_extras.py:渲染探測要執行外部程式(Chromium),
# CrUX 要讀 API key。這支腳本本身只對目標站發唯讀請求,兩件事都不做。
# 找不到 audit_extras.py 時(例如 Agensi 版),兩項標為未量測並寫明原因,其餘檢測照常。
# 只吞「這個模組不存在」;模組存在但裡面壞掉,必須照常報錯,不能被當成沒裝。
try:
    import audit_extras
except ModuleNotFoundError as exc:
    if exc.name != "audit_extras":
        raise
    audit_extras = None

NO_EXTRAS_RENDER = ("此安裝不含選配模組 audit_extras.py,未執行 JavaScript 渲染比對。"
                    "靜態主內容量測不受影響,CSR 空殼仍會被抓到。")
NO_EXTRAS_CWV = ("此安裝不含選配模組 audit_extras.py,未查詢 CrUX。"
                 "CWV 屬使用者體驗訊號,與 AI 檢索無直接因果關係。")


def load_bots() -> dict:
    if EMBEDDED_BOTS is not None:
        return EMBEDDED_BOTS
    try:
        return json.loads(BOTS_FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise SystemExit(f"找不到 bot 清單 {BOTS_FILE}。audit.py 要放在 skill 目錄的 "
                         f"scripts/ 底下,旁邊要有 data/ai-bots.json。") from None

BROWSER_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
AUDIT_UA_SUFFIX = " (+aeo-audit; open-source AEO auditor)"

# CDN / WAF 擋人的典型訊號。robots.txt 是宣告,這些才是實際執行層。
CHALLENGE_MARKERS = [
    "just a moment",
    "attention required",
    "cf-chl",
    "checking your browser",
    "enable javascript and cookies to continue",
    "access denied",
    "request blocked",
]

BOILERPLATE_TAGS = ["script", "style", "noscript", "nav", "header", "footer", "aside", "form", "svg"]


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def norm_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def origin_of(url: str) -> str:
    p = urlparse(url)
    return f"{p.scheme}://{p.netloc}"


# --------------------------------------------------------------------------
# robots.txt:宣告層
# --------------------------------------------------------------------------

def fetch_robots(client: httpx.Client, origin: str) -> dict:
    url = urljoin(origin + "/", "robots.txt")
    try:
        r = client.get(url)
    except httpx.HTTPError as exc:
        return {"url": url, "status": None, "error": str(exc), "body": None}
    body = r.text if r.status_code == 200 else None
    return {"url": url, "status": r.status_code, "error": None, "body": body}


def evaluate_declared(robots_body: str | None, target_url: str, bots: list[dict]) -> list[dict]:
    """用 protego 解析,避免自己實作 group 合併與最長前綴匹配的坑。

    robots.txt 不存在或回 404 時,依標準視為全部放行 — 這是常見誤判來源,
    所以在結果裡標明 basis,讓報告能說清楚結論怎麼來的。
    """
    if robots_body is None:
        return [
            {**b, "declared_allowed": True, "basis": "no-robots-txt"}
            for b in bots
        ]
    parser = Protego.parse(robots_body)
    out = []
    for b in bots:
        try:
            token = rule_token(robots_body, b)
            allowed = parser.can_fetch(target_url, token)
        except Exception as exc:  # 壞掉的 robots.txt 本身就是一個發現
            out.append({**b, "declared_allowed": None, "basis": f"parse-error: {exc}"})
            continue
        row = {**b, "declared_allowed": bool(allowed), "basis": "robots.txt"}
        if token != b["ua"]:
            # 報告要寫出來,否則站方看不懂 robots.txt 沒寫到的 bot 為什麼被判封鎖
            row["declared_via"] = token
        out.append(row)
    return out


UA_LINE_RE = re.compile(r"^[ \t]*user[- ]?agent(?:[ \t]*:|[ \t]+)([^#\r\n]*)",
                        re.IGNORECASE | re.MULTILINE)


def has_own_group(robots_body: str, token: str) -> bool:
    """robots.txt 有沒有套用到這個 bot 名稱的群組(* 不算)。

    群組套不套用交給 protego 判斷,不自己比對:各版的規則不同(0.7 起只在
    token 邊界比對),自己寫一套,結論會和宣告層的 can_fetch 對不上。
    下面的網址只是給 protego 比對路徑用的佔位,不會連線。
    """
    for m in UA_LINE_RE.finditer(robots_body):
        agent = m.group(1).strip()
        if agent and agent != "*" and not Protego.parse(
                f"User-agent: {agent}\nDisallow: /\n").can_fetch("https://example.com/", token):
            return True
    return False


def rule_token(robots_body: str, bot: dict) -> str:
    """宣告層拿哪個名字查 robots.txt。

    有的 bot 官方明講:robots.txt 沒點名它、卻點名了另一個 bot 時,改照那個 bot
    的規則(Applebot 照 Googlebot),而不是落到 * 群組。其他 bot 一律用自己的名字。
    """
    fallback = bot.get("robots_fallback")
    if (fallback and not has_own_group(robots_body, bot["ua"])
            and has_own_group(robots_body, fallback)):
        return fallback
    return bot["ua"]


# --------------------------------------------------------------------------
# 實測層:CDN / WAF 才是真正執行阻擋的地方
# --------------------------------------------------------------------------

def probe_once(url: str, ua: str, timeout: float,
               baseline_status: int, baseline_bytes: int) -> dict:
    """帶指定 User-Agent 實際發一次請求,並和瀏覽器 UA 的結果對照。

    reason 是給人讀的說明,措辭可能調整;reason_code 是給程式判讀的穩定代碼
    (apify/ 的 Actor 靠它把結論寫成英文)。新增一種判定時兩者都要給。

    只看絕對狀態碼會漏掉最陰險的一種阻擋:差別待遇。瀏覽器拿 200、
    bot 拿 404 或拿到只剩十分之一的內容,對 AI 而言等同被擋,
    但站方通常不知情,因為它不會出現在任何 robots.txt 裡。
    """
    headers = {"User-Agent": ua + AUDIT_UA_SUFFIX, "Accept": "text/html,*/*"}
    try:
        with httpx.Client(follow_redirects=True, timeout=timeout, headers=headers) as c:
            r = c.get(url)
    except httpx.HTTPError as exc:
        return {"status": None, "bytes": 0, "blocked": True,
                "reason": f"network-error: {exc}", "reason_code": "network_error"}

    size = len(r.content)
    base = {"status": r.status_code, "bytes": size}

    if r.status_code in (401, 403, 429):
        return {**base, "blocked": True, "reason": f"http-{r.status_code}",
                "reason_code": "http_block"}

    lowered = r.text[:4000].lower()
    marker = next((m for m in CHALLENGE_MARKERS if m in lowered), None)
    if marker:
        return {**base, "blocked": True, "reason": f"challenge-page: {marker!r}",
                "reason_code": "challenge_page"}

    if r.status_code >= 500:
        return {**base, "blocked": None, "reason": "server-error(無法判定,建議重測)",
                "reason_code": "server_error"}

    # 差別待遇:同一網址,瀏覽器可讀而此 bot 不可讀
    if baseline_status == 200 and r.status_code != 200:
        return {**base, "blocked": True,
                "reason": f"差別待遇:瀏覽器 UA 得 200,此 bot 得 {r.status_code}",
                "reason_code": "differential_status"}

    # 軟性阻擋:狀態碼正常但內容被抽掉大半
    if baseline_bytes > 2000 and size < baseline_bytes * 0.4:
        return {**base, "blocked": True,
                "reason": f"內容量僅為瀏覽器版本的 {size / baseline_bytes:.0%},疑似差別供稿",
                "reason_code": "differential_size"}

    return {**base, "blocked": False, "reason": "ok", "reason_code": "ok"}


def live_probe(url: str, ua: str, timeout: float,
               baseline_status: int, baseline_bytes: int,
               confirm: int = 3, gap: float = 1.5) -> dict:
    """實測一次;判定為封鎖時再重測幾次,把「機率性阻擋」和「政策」分開。

    為什麼非做不可:實測發現 Cloudflare 這類 bot 管理是**機率性**的。
    同一個 UA、同一個網址,間隔發四次得到 403 / 200 / 200 / 403。
    (不是速率限制——連發八次反而全部 200,所以「放慢就好」是錯的解法。)

    單次探測等於把擲硬幣的結果寫進報告。實跑 openai.com 三次,20 個 bot
    裡有 5 個判定會翻轉。對一個主打方法論可稽核的工具,同一個站跑兩次給出
    不同答案是最不能留的缺陷,所以這裡寧可多花幾個請求換可重現性。

    抽樣必須**對稱**:每個 bot 都測 confirm 次,不論首測結果。

    這一版原本只在首測判定為封鎖時複驗,想省請求。實測證明那是錯的:
    修好之後重跑 openai.com 三輪,仍有 6 個 bot 判定翻轉,因為「放行」
    是單一樣本——首測僥倖通過就不再複驗,於是同一個 bot 可能這輪 ok、
    下輪 BLOCKED。不對稱抽樣把偏誤留在最不該留的方向(誤報為通過)。

    成本是請求數乘以 confirm 倍,這是可重現性的價碼,寫在 --confirm 說明裡
    讓使用者自己決定。要快就 --confirm 1,但那等於接受單次探測不可重現。

    仍然存在的限制:機率性現象無法用有限樣本完全消除。p=0.5 的 bot 在
    3 個樣本下仍有約 25% 的機率被歸成乾淨的是非題。所以 k/N 一律輸出,
    讓不確定性留在數字上,而不是被判定吃掉。
    """
    n = max(1, confirm)
    results = []
    for i in range(n):
        if i:
            # 樣本之間要留間隔。連續發出的請求會落在同一個判定窗口裡,
            # 樣本會高度相關,那就失去複驗的意義了。
            time.sleep(gap)
        results.append(probe_once(url, ua, timeout, baseline_status, baseline_bytes))

    hits = [r for r in results if r.get("blocked") is True]
    k = len(hits)
    if not hits:
        return {**results[0], "samples": n, "blocked_samples": 0, "consistent": True}
    if k == n:
        return {**hits[0], "samples": n, "blocked_samples": k, "consistent": True}

    # 混合結果。這種 bot 有時進得來、有時進不來,兩種說法都不誠實,
    # 所以獨立標記出來,不讓它偽裝成乾淨的是非題。
    passed = next(r for r in results if r.get("blocked") is not True)
    return {**passed, "blocked": None, "samples": n, "blocked_samples": k,
            "consistent": False, "reason_code": "intermittent",
            "reason": (f"間歇性阻擋:{n} 次中 {k} 次被擋"
                       f"(樣本:{hits[0].get('reason')})。"
                       f"多半是 CDN 的機率性 bot 偵測,不是站方政策。")}


# --------------------------------------------------------------------------
# 內容萃取
# --------------------------------------------------------------------------

def main_text(html: str) -> str:
    """取主內容區的可見文字。

    整頁比對會被導覽列與頁尾稀釋,長短頁的行為也不一致,
    所以先去掉 boilerplate,再優先取 <main>/<article>。
    """
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(BOILERPLATE_TAGS):
        tag.decompose()
    node = soup.find("main") or soup.find("article") or soup.body or soup
    return norm_ws(node.get_text(" "))


# 靜態主內容的字數門檻。state 只說內容多寡,不說原因:CSR 空殼(0 字元、只剩一句
# 「請開啟 JavaScript」)和本來就短的靜態頁都會落在 empty。是不是空殼,看下面的證據。
# 值訂得比任何有內容的頁面都低,寧可漏報也不要把正常的短頁面誤判成空殼。
EMPTY_MAIN_CHARS = 200
THIN_MAIN_CHARS = 500

# 「內容靠 JavaScript 才出現」的證據,只從靜態 HTML 找,每一條都對應報告裡的一個代號。
# 常見框架的掛載點:React、Vue、Next.js、Nuxt、Gatsby、Svelte、Quasar,以及 Angular 的 <app-root>。
MOUNT_IDS = ("root", "app", "__next", "__nuxt", "___gatsby", "svelte", "q-app")
MOUNT_TAGS = ("app-root",)
# 框架的資料區塊。伺服器端渲染的頁面同樣會有,所以只列出、不單獨成立。
FRAMEWORK_MARKERS = ("__NEXT_DATA__", "self.__next_f", "__NUXT__", "__NUXT_DATA__",
                     "__sveltekit", "__remixContext")
ASKS_FOR_JS_RE = re.compile(
    r"(?:enable|turn on|require|開啟|啟用|打開|允許).{0,20}javascript"
    r"|javascript.{0,30}(?:enabled|required|disabled|停用)", re.IGNORECASE)
# inline script 取得某個元素、再往裡面寫東西。只有目標是掛載點或主內容容器才算:
# 追蹤碼(createElement 再 insertBefore)、把年份填進頁尾,寫入的都不是主內容。
FILL_TARGET_RE = re.compile(r"""getElementById\(\s*["']([\w-]+)["']"""
                            r"""|(?:querySelector|mount)\(\s*["']#([\w-]+)["']"""
                            r"""|\bel\s*:\s*["']#([\w-]+)["']""")
FILL_WRITE_RE = re.compile(
    r"\.innerHTML\s*=|\.(?:appendChild|append|prepend|insertAdjacentHTML|replaceChildren)\s*\("
    r"|\b(?:render|mount|hydrate|createRoot|hydrateRoot|createApp)\s*\(|\bnew\s+Vue\s*\(")


def runnable_script(tag) -> bool:
    """瀏覽器會執行的 <script>。JSON-LD、JSON 資料區塊、模板都不算。"""
    kind = (tag.get("type") or "").strip().lower()
    return kind in ("", "module") or "javascript" in kind or "ecmascript" in kind


def find_js_signals(html: str, page_text: str) -> tuple[list[str], int]:
    """在靜態 HTML 裡找內容靠 JavaScript 渲染的證據。回傳 (證據代號, 可執行的 script 數)。"""
    soup = BeautifulSoup(html, "html.parser")
    scripts = soup.find_all("script")
    runnable = [s for s in scripts if runnable_script(s)]
    signals: list[str] = []

    mounts = [(f"#{i}", soup.find(id=i)) for i in MOUNT_IDS]
    mounts += [(f"<{t}>", soup.find(t)) for t in MOUNT_TAGS]
    signals += [f"empty-mount:{label}" for label, node in mounts
                if node is not None and not norm_ws(node.get_text(" "))]

    if any("javascript" in n.get_text(" ").lower() for n in soup.find_all("noscript")):
        signals.append("asks-for-js:noscript")
    if ASKS_FOR_JS_RE.search(page_text):
        signals.append("asks-for-js:text")

    containers = set(MOUNT_IDS) | {n["id"] for n in soup.find_all(["main", "article"])
                                   if n.get("id")}
    for s in runnable:
        code = s.string or ""
        if not FILL_WRITE_RE.search(code):
            continue
        for m in FILL_TARGET_RE.finditer(code):
            target = next(g for g in m.groups() if g)
            hit = f"script-fills:#{target}"
            if target in containers and hit not in signals:
                signals.append(hit)

    blob = " ".join(f'{s.get("id", "")} {s.string or ""}' for s in scripts)
    signals += [f"framework-data:{k}" for k in FRAMEWORK_MARKERS if k in blob]
    return signals, len(runnable)


def static_note(state: str, chars: int, likely: bool, signals: list[str],
                script_count: int) -> str:
    """note 只在有證據時才說 CSR、才建議 SSR。沒有證據就照實說頁面短。"""
    if state == "ok":
        return f"靜態主內容 {chars} 個字元,爬蟲讀得到。"
    head = (f"靜態 HTML 的主內容只有 {chars} 個字元。" if state == "empty"
            else f"靜態主內容僅 {chars} 個字元,偏少。")
    if likely:
        evidence = f"HTML 裡有內容靠 JavaScript 渲染的證據({'、'.join(signals)})。"
        if state == "empty":
            return head + evidence + (
                "AI 爬蟲不執行 JavaScript,這代表它們實質上讀不到任何內容——不論狀態碼是不是 200。"
                "這是 CSR 單頁應用的典型樣子,修法是導入 SSR 或預先渲染。")
        return head + evidence + (
            "主內容可能有一部分要執行 JavaScript 才出現,重要的內容建議改用 SSR 或預先渲染輸出。")
    if script_count == 0:
        return head + (
            "這一頁沒有任何可執行的 JavaScript,所以不是 CSR 空殼:爬蟲讀到的就是訪客看到的"
            "全部內容,只是內容本來就少。希望這一頁被 AI 引用的話,需要的是更多內容,"
            "導入 SSR 或預先渲染不會有幫助。")
    frameworks = [s.split(":", 1)[1] for s in signals if s.startswith("framework-data:")]
    hint = (f"頁面帶有 JavaScript 框架的資料區塊({'、'.join(frameworks)}),"
            f"但伺服器端渲染的頁面也會有,不能據此判定。") if frameworks else ""
    return head + (
        f"頁面有 {script_count} 個 script,但 HTML 裡找不到內容靠 JavaScript 渲染的證據"
        f"(空的掛載點、要求開啟 JavaScript 的訊息、把內容寫進主內容區的 script)。{hint}"
        f"無法判定是 CSR 空殼,較可能是本來就短的頁面;用瀏覽器打開,"
        f"看到的文字明顯比 {chars} 個字元多,才是渲染問題。")


def assess_static_content(page_text: str, html: str) -> dict:
    """量爬蟲實際讀得到多少字。**無條件執行,不依賴 Playwright。**

    為什麼獨立成一項:原本只有 render_gap 會抓到 CSR 空殼,而那項需要
    Chromium。實跑 104.com.tw(純 Vue CSR)時用 --skip-render,靜態主內容
    是 0 字元、可見文字只有一句「請開啟 JavaScript」,報告卻在首頁大字寫
    「檢索型 Bot 放行 6/10」——對所有 AI 爬蟲 100% 隱形的站拿到了綠燈。

    「可達」和「讀得到東西」是兩件事。狀態碼 200 只證明前者。
    這個量測不需要任何額外相依,main_text() 本來就在算了,沒有理由讓
    最嚴重的失敗模式掛在一個可選相依上。

    但「字少」也不等於「空殼」。2026-12-06 實跑 example.com:主內容 156 字元、
    整頁沒有任何 <script>,舊版卻寫「這通常是 CSR 單頁應用,修法是導入 SSR」。
    所以 state 照舊只看字數,是不是 JavaScript 空殼另外看 likely_js_shell:
    內容偏少、頁面有可執行的 script、而且找得到 framework-data 以外的證據,才成立。
    """
    chars = len(page_text)
    signals, script_count = find_js_signals(html, page_text)
    if chars < EMPTY_MAIN_CHARS:
        state = "empty"
    elif chars < THIN_MAIN_CHARS:
        state = "thin"
    else:
        state = "ok"
    strong = [s for s in signals if not s.startswith("framework-data:")]
    likely = state != "ok" and script_count > 0 and bool(strong)
    return {"main_chars": chars, "sentence_count": len(sentences(page_text)),
            "state": state,
            "note": static_note(state, chars, likely, signals, script_count),
            "likely_js_shell": likely, "js_app_signals": signals,
            "script_count": script_count,
            "thresholds": {"empty": EMPTY_MAIN_CHARS, "thin": THIN_MAIN_CHARS}}


def sentences(text: str, min_len: int = 25) -> list[str]:
    parts = re.split(r"(?<=[。．.!?！？;；])\s*|\n+", text)
    return [norm_ws(p) for p in parts if p and len(norm_ws(p)) >= min_len]


# --------------------------------------------------------------------------
# JSON-LD
# --------------------------------------------------------------------------

def extract_jsonld(html: str) -> dict:
    soup = BeautifulSoup(html, "html.parser")
    blocks, errors = [], []
    for i, tag in enumerate(soup.find_all("script", attrs={"type": "application/ld+json"})):
        raw = tag.string or tag.get_text()
        if not raw or not raw.strip():
            errors.append({"block": i, "error": "empty block"})
            continue
        try:
            blocks.append(json.loads(raw))
        except json.JSONDecodeError as exc:
            # 語法錯的 JSON-LD 會被搜尋引擎整塊忽略,等同不存在。
            errors.append({"block": i, "error": f"invalid JSON: {exc}"})
    return {"blocks": blocks, "parse_errors": errors}


def _flatten(obj) -> list[dict]:
    out = []
    if isinstance(obj, list):
        for item in obj:
            out.extend(_flatten(item))
    elif isinstance(obj, dict):
        out.append(obj)
        if "@graph" in obj:
            out.extend(_flatten(obj["@graph"]))
    return out


def analyze_jsonld(parsed: dict, page_text: str) -> dict:
    entities = _flatten(parsed["blocks"])
    types: list[str] = []
    for e in entities:
        t = e.get("@type")
        if isinstance(t, list):
            types.extend(str(x) for x in t)
        elif t:
            types.append(str(t))

    org = [e for e in entities if "Organization" in str(e.get("@type", "")) or
           str(e.get("@type", "")).endswith(("Corporation", "LocalBusiness"))]
    faq = [e for e in entities if "FAQPage" in str(e.get("@type", ""))]

    same_as: list[str] = []
    for e in org:
        v = e.get("sameAs")
        if isinstance(v, str):
            same_as.append(v)
        elif isinstance(v, list):
            same_as.extend(str(x) for x in v)

    # FAQ 答案若不在可見內容裡,Google 會視為不一致而忽略;LLM 也讀不到上下文。
    mismatched = []
    haystack = norm_ws(page_text)
    for e in faq:
        for q in _flatten(e.get("mainEntity", [])):
            ans = _flatten(q.get("acceptedAnswer", []))
            for a in ans:
                body = norm_ws(BeautifulSoup(str(a.get("text", "")), "html.parser").get_text(" "))
                probe = body[:60]
                if probe and probe not in haystack:
                    mismatched.append({"question": norm_ws(str(q.get("name", "")))[:120],
                                       "answer_head": probe})

    return {
        "entity_count": len(entities),
        "types": sorted(set(types)),
        "has_organization": bool(org),
        "has_faqpage": bool(faq),
        "organization_has_id": any("@id" in e for e in org),
        "same_as": same_as,
        "same_as_count": len(same_as),
        "faq_answers_not_in_visible_text": mismatched,
        "parse_errors": parsed["parse_errors"],
    }


# --------------------------------------------------------------------------
# 渲染落差(渲染本身由 audit_extras.run_render_probe 執行,這裡只做比對)
# --------------------------------------------------------------------------

def compare_render(static_html: str, rendered: dict) -> dict:
    """量兩件事,而不是一個比例。

    比例容易被 boilerplate 與頁長扭曲;真正對業務有意義的是
    「哪些實際句子只有渲染後才出現」— 那些就是 AI 抓不到的內容。
    """
    if not rendered.get("available"):
        return {"measured": False, "reason": rendered.get("reason", "unknown")}

    s_text = main_text(static_html)
    r_text = norm_ws(rendered.get("main_text", ""))
    s_len, r_len = len(s_text), len(r_text)
    ratio = round(s_len / r_len, 4) if r_len else None

    r_sents = sentences(r_text)
    missing = [s for s in r_sents if s[:50] not in s_text]
    coverage = round(1 - len(missing) / len(r_sents), 4) if r_sents else None

    return {
        "measured": True,
        "static_main_chars": s_len,
        "rendered_main_chars": r_len,
        "static_to_rendered_ratio": ratio,
        "rendered_sentence_count": len(r_sents),
        "sentences_missing_from_static": len(missing),
        "sentence_coverage": coverage,
        "missing_samples": missing[:5],
    }


# --------------------------------------------------------------------------
# 主流程
# --------------------------------------------------------------------------

def audit(url: str, timeout: float, skip_render: bool, skip_probe: bool,
          crux_key: str | None, confirm: int = 3) -> dict:
    bots = load_bots()
    origin = origin_of(url)

    with httpx.Client(follow_redirects=True, timeout=timeout,
                      headers={"User-Agent": BROWSER_UA}) as client:
        robots = fetch_robots(client, origin)
        page = client.get(url)
        html = page.text

    declared = evaluate_declared(robots["body"], url, bots["bots"])

    for row in declared:
        # 宣告已擋就不必再實測,省請求也避免無謂打擾對方伺服器。例外是官方說可能
        # 不理會 robots.txt 的 bot:robots.txt 擋不擋得住它,只有實測知道。
        binding = row.get("robots_txt") != "may_ignore"
        if skip_probe or (row["declared_allowed"] is False and binding):
            row["live"] = {"status": None, "blocked": None,
                           "reason": "skipped" if skip_probe else "declared-disallowed",
                           "reason_code": "skipped" if skip_probe else "declared_disallowed"}
        else:
            row["live"] = live_probe(url, row["ua"], timeout,
                                     page.status_code, len(page.content),
                                     confirm=confirm)

    parsed = extract_jsonld(html)
    page_text = main_text(html)

    if skip_render:
        rendered = {"available": False, "reason": "使用者以 --skip-render 跳過"}
    elif audit_extras is None:
        rendered = {"available": False, "reason": NO_EXTRAS_RENDER}
    else:
        rendered = audit_extras.run_render_probe(url, timeout)

    # Core Web Vitals 獨立呈現,不併入 AEO 判讀
    cwv = (audit_extras.fetch_crux(url, crux_key, timeout) if audit_extras is not None
           else {"available": False, "reason": NO_EXTRAS_CWV})

    return {
        "tool": "aeo-technical-audit",
        "schema_version": 1,
        "audited_at": now_iso(),
        "target": {"url": url, "origin": origin,
                   "final_status": page.status_code,
                   "html_bytes": len(page.content)},
        "bot_list_reviewed": bots["list_reviewed"],
        "robots_txt": {k: v for k, v in robots.items() if k != "body"},
        "robots_txt_present": robots["body"] is not None,
        "bots": declared,
        "probe_confirmations": 1 if skip_probe else confirm,
        "static_content": assess_static_content(page_text, html),
        "structured_data": analyze_jsonld(parsed, page_text),
        "render_gap": compare_render(html, rendered),
        "core_web_vitals": cwv,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="AEO 技術稽核(確定性量測層)")
    ap.add_argument("url")
    ap.add_argument("-o", "--out", help="輸出 JSON 路徑(預設依網域與日期自動命名)")
    ap.add_argument("--timeout", type=float, default=25.0)
    ap.add_argument("--skip-render", action="store_true", help="跳過 Playwright 渲染比對")
    ap.add_argument("--skip-probe", action="store_true", help="跳過對目標站的實測請求")
    ap.add_argument("--confirm", type=int, default=3, metavar="N",
                    help="每個 bot 的探測次數(預設 3)。CDN 的 bot 偵測是機率性的,"
                         "單次探測不可重現。請求數為 bot 數 × N,設 1 可換取速度,"
                         "但等於接受判定不可重現。")
    ap.add_argument("--crux-key", default=None,
                    help="CrUX API key(或設環境變數 CRUX_API_KEY;需要 audit_extras.py)")
    args = ap.parse_args()

    result = audit(args.url, args.timeout, args.skip_render, args.skip_probe, args.crux_key,
                   confirm=max(1, args.confirm))

    host = urlparse(args.url).netloc.replace(":", "_")
    out = Path(args.out) if args.out else Path(
        f"aeo-audit-{host}-{datetime.now().strftime('%Y%m%d')}.json")
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(str(out.resolve()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
