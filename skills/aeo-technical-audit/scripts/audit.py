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

def live_probe(url: str, ua: str, timeout: float,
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
          crux_key: str | None) -> dict:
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
                                     page.status_code, len(page.content))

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
    ap.add_argument("--crux-key", default=None, help="CrUX API key(或設環境變數 CRUX_API_KEY)")
    args = ap.parse_args()

    import os
    key = args.crux_key or os.environ.get("CRUX_API_KEY")

    result = audit(args.url, args.timeout, args.skip_render, args.skip_probe, key)

    host = urlparse(args.url).netloc.replace(":", "_")
    out = Path(args.out) if args.out else Path(
        f"aeo-audit-{host}-{datetime.now().strftime('%Y%m%d')}.json")
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(str(out.resolve()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
