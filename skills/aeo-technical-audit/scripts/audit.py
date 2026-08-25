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
import subprocess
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
            allowed = parser.can_fetch(target_url, b["ua"])
        except Exception as exc:  # 壞掉的 robots.txt 本身就是一個發現
            out.append({**b, "declared_allowed": None, "basis": f"parse-error: {exc}"})
            continue
        out.append({**b, "declared_allowed": bool(allowed), "basis": "robots.txt"})
    return out


# --------------------------------------------------------------------------
# 實測層:CDN / WAF 才是真正執行阻擋的地方
# --------------------------------------------------------------------------

def probe_once(url: str, ua: str, timeout: float,
               baseline_status: int, baseline_bytes: int) -> dict:
    """帶指定 User-Agent 實際發一次請求,並和瀏覽器 UA 的結果對照。

    只看絕對狀態碼會漏掉最陰險的一種阻擋:差別待遇。瀏覽器拿 200、
    bot 拿 404 或拿到只剩十分之一的內容,對 AI 而言等同被擋,
    但站方通常不知情,因為它不會出現在任何 robots.txt 裡。
    """
    headers = {"User-Agent": ua + AUDIT_UA_SUFFIX, "Accept": "text/html,*/*"}
    try:
        with httpx.Client(follow_redirects=True, timeout=timeout, headers=headers) as c:
            r = c.get(url)
    except httpx.HTTPError as exc:
        return {"status": None, "bytes": 0, "blocked": True, "reason": f"network-error: {exc}"}

    size = len(r.content)
    base = {"status": r.status_code, "bytes": size}

    if r.status_code in (401, 403, 429):
        return {**base, "blocked": True, "reason": f"http-{r.status_code}"}

    lowered = r.text[:4000].lower()
    marker = next((m for m in CHALLENGE_MARKERS if m in lowered), None)
    if marker:
        return {**base, "blocked": True, "reason": f"challenge-page: {marker!r}"}

    if r.status_code >= 500:
        return {**base, "blocked": None, "reason": "server-error(無法判定,建議重測)"}

    # 差別待遇:同一網址,瀏覽器可讀而此 bot 不可讀
    if baseline_status == 200 and r.status_code != 200:
        return {**base, "blocked": True,
                "reason": f"差別待遇:瀏覽器 UA 得 200,此 bot 得 {r.status_code}"}

    # 軟性阻擋:狀態碼正常但內容被抽掉大半
    if baseline_bytes > 2000 and size < baseline_bytes * 0.4:
        return {**base, "blocked": True,
                "reason": f"內容量僅為瀏覽器版本的 {size / baseline_bytes:.0%},疑似差別供稿"}

    return {**base, "blocked": False, "reason": "ok"}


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
            "consistent": False,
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


# 靜態主內容低於這個字數,就當作「爬蟲拿不到內容」。
# 抓的是 CSR 空殼:主內容 0 字元、整頁只剩一句「請開啟 JavaScript」。
# 值訂得比任何有內容的頁面都低,寧可漏報也不要把正常的短頁面誤判成空殼。
EMPTY_MAIN_CHARS = 200
THIN_MAIN_CHARS = 500


def assess_static_content(page_text: str) -> dict:
    """量爬蟲實際讀得到多少字。**無條件執行,不依賴 Playwright。**

    為什麼獨立成一項:原本只有 render_gap 會抓到 CSR 空殼,而那項需要
    Chromium。實跑 104.com.tw(純 Vue CSR)時用 --skip-render,靜態主內容
    是 0 字元、可見文字只有一句「請開啟 JavaScript」,報告卻在首頁大字寫
    「檢索型 Bot 放行 6/10」——對所有 AI 爬蟲 100% 隱形的站拿到了綠燈。

    「可達」和「讀得到東西」是兩件事。狀態碼 200 只證明前者。
    這個量測不需要任何額外相依,main_text() 本來就在算了,沒有理由讓
    最嚴重的失敗模式掛在一個可選相依上。
    """
    chars = len(page_text)
    if chars < EMPTY_MAIN_CHARS:
        state, note = "empty", (
            f"靜態 HTML 的主內容只有 {chars} 個字元。AI 爬蟲不執行 JavaScript,"
            f"這代表它們實質上讀不到任何內容——不論狀態碼是不是 200。"
            f"這通常是 CSR 單頁應用,修法是導入 SSR 或預先渲染。")
    elif chars < THIN_MAIN_CHARS:
        state, note = "thin", (
            f"靜態主內容僅 {chars} 個字元,偏少。若這一頁本來就短可以忽略,"
            f"否則要確認主要內容是不是靠 JavaScript 才出現。")
    else:
        state, note = "ok", f"靜態主內容 {chars} 個字元,爬蟲讀得到。"
    return {"main_chars": chars, "sentence_count": len(sentences(page_text)),
            "state": state, "note": note,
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
# 渲染落差
# --------------------------------------------------------------------------

def run_render_probe(url: str, timeout: float) -> dict:
    """呼叫獨立的 Playwright 腳本。

    刻意用 subprocess 隔離:Playwright 是安裝阻力最大的相依,
    裝不起來時本工具其餘部分仍應完整可用,而不是整個失敗。
    """
    script = HERE / "render_probe.py"
    try:
        proc = subprocess.run(
            ["uv", "run", "--script", str(script), url, "--timeout", str(timeout)],
            capture_output=True, text=True, timeout=timeout * 3 + 90,
        )
    except FileNotFoundError:
        return {"available": False, "reason": "找不到 uv,無法執行渲染探測"}
    except subprocess.TimeoutExpired:
        return {"available": False, "reason": "渲染探測逾時"}
    if proc.returncode != 0:
        # render_probe 以 JSON 回報錯誤,取出可讀的那一句就好。
        # 原始 JSON 外殼進到報告裡對讀報告的人沒有任何幫助。
        raw = (proc.stderr or "").strip()
        reason = ""
        for line in reversed(raw.splitlines()):
            try:
                reason = json.loads(line).get("error", "")
                break
            except json.JSONDecodeError:
                continue
        if not reason:
            reason = " / ".join(raw.splitlines()[-2:]) or "未知錯誤"
        return {"available": False, "reason": reason}
    try:
        return {"available": True, **json.loads(proc.stdout)}
    except json.JSONDecodeError:
        return {"available": False, "reason": "渲染探測回傳非 JSON"}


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
# Core Web Vitals(獨立呈現,不併入 AEO 判讀)
# --------------------------------------------------------------------------

def fetch_crux(url: str, api_key: str | None, timeout: float) -> dict:
    if not api_key:
        return {"available": False,
                "reason": "未設定 CRUX_API_KEY,已跳過。CWV 屬使用者體驗訊號,與 AI 檢索無直接因果關係。"}
    endpoint = "https://chromeuxreport.googleapis.com/v1/records:queryRecord"
    try:
        r = httpx.post(endpoint, params={"key": api_key},
                       json={"url": url, "formFactor": "PHONE"}, timeout=timeout)
    except httpx.HTTPError as exc:
        return {"available": False, "reason": f"network-error: {exc}"}
    if r.status_code == 404:
        return {"available": False,
                "reason": "CrUX 無此網址的真實使用者資料(流量不足),無法提供 field data。"}
    if r.status_code != 200:
        return {"available": False, "reason": f"CrUX API {r.status_code}: {r.text[:200]}"}

    metrics = r.json().get("record", {}).get("metrics", {})
    wanted = {"largest_contentful_paint": "LCP",
              "interaction_to_next_paint": "INP",
              "cumulative_layout_shift": "CLS"}
    out = {}
    for key, label in wanted.items():
        m = metrics.get(key)
        if m:
            out[label] = {"p75": m.get("percentiles", {}).get("p75")}
    return {"available": True, "source": "CrUX field data (p75, phone)", "metrics": out}


# --------------------------------------------------------------------------
# 主流程
# --------------------------------------------------------------------------

def audit(url: str, timeout: float, skip_render: bool, skip_probe: bool,
          crux_key: str | None, confirm: int = 3) -> dict:
    bots = json.loads(BOTS_FILE.read_text(encoding="utf-8"))
    origin = origin_of(url)

    with httpx.Client(follow_redirects=True, timeout=timeout,
                      headers={"User-Agent": BROWSER_UA}) as client:
        robots = fetch_robots(client, origin)
        page = client.get(url)
        html = page.text

    declared = evaluate_declared(robots["body"], url, bots["bots"])

    for row in declared:
        if skip_probe or row["declared_allowed"] is False:
            # 宣告已擋就不必再實測,省請求也避免無謂打擾對方伺服器
            row["live"] = {"status": None, "blocked": None,
                           "reason": "skipped" if skip_probe else "declared-disallowed"}
        else:
            row["live"] = live_probe(url, row["ua"], timeout,
                                     page.status_code, len(page.content),
                                     confirm=confirm)

    parsed = extract_jsonld(html)
    page_text = main_text(html)

    rendered = {"available": False, "reason": "使用者以 --skip-render 跳過"} if skip_render \
        else run_render_probe(url, timeout)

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
        "static_content": assess_static_content(page_text),
        "structured_data": analyze_jsonld(parsed, page_text),
        "render_gap": compare_render(html, rendered),
        "core_web_vitals": fetch_crux(url, crux_key, timeout),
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
    ap.add_argument("--crux-key", default=None, help="CrUX API key(或設環境變數 CRUX_API_KEY)")
    args = ap.parse_args()

    import os
    key = args.crux_key or os.environ.get("CRUX_API_KEY")

    result = audit(args.url, args.timeout, args.skip_render, args.skip_probe, key,
                   confirm=max(1, args.confirm))

    host = urlparse(args.url).netloc.replace(":", "_")
    out = Path(args.out) if args.out else Path(
        f"aeo-audit-{host}-{datetime.now().strftime('%Y%m%d')}.json")
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(str(out.resolve()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
