"""audit.py 的選配量測:渲染落差(需要 Chromium)與 Core Web Vitals(需要 CrUX API key)。

為什麼和 audit.py 分開:audit.py 本身只對目標站發唯讀 GET,不執行外部程式,
也不讀任何金鑰。這兩項各需要其中一種,所以放在這裡。audit.py 找得到這個檔案
就用,找不到(例如 Agensi 版只交付單支腳本)就把兩項標為未量測,其餘檢測照常。

這不是獨立腳本,由 audit.py 匯入;httpx 沿用 audit.py 宣告的相依。
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import httpx

HERE = Path(__file__).resolve().parent


# --------------------------------------------------------------------------
# 渲染落差:執行 render_probe.py 取得渲染後的主內容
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


# --------------------------------------------------------------------------
# Core Web Vitals(獨立呈現,不併入 AEO 判讀)
# --------------------------------------------------------------------------

def fetch_crux(url: str, api_key: str | None, timeout: float) -> dict:
    api_key = api_key or os.environ.get("CRUX_API_KEY")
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
