#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = ["httpx>=0.27"]
# ///
"""AEO 可見度量測 — 多引擎、多次採樣。

三個非談不可的前提,全部反映在這支腳本的設計上:

1. 這是代理量測,不是真實 SERP。用 API 拿到的答案和使用者在 chatgpt.com
   看到的不是同一件事(系統提示、檢索管線、個人化、地區都不同)。
   所以輸出一律標明 measurement_type: proxy,報告不得宣稱等同產品行為。

2. 引擎回答具非決定性。同一問題問十次會有十個結果,單次量測毫無意義。
   因此可見度是機率值(n 次中被引用幾次),不是布林值。

3. 成本會以乘法成長(query 數 × 引擎數 × 採樣次數)。
   使用者被 API 帳單嚇到一次就不會再跑第二次,所以預設先估價再執行。

順帶產出 Share of Voice:記錄每次回答中「所有」被引用的網域,
而不只看自己有沒有上榜。對客戶而言「AI 都在引用誰」比自己的分數有用得多。

這支腳本只負責打 API 與流程。網域比對、引用率、變異數、Share of Voice
全部在同目錄的 compute_sov.py,Agensi 版也用那一份,兩個版本的數字才會一致。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path

import httpx

# 不論是 `uv run --script` 直接執行,還是測試以檔案路徑載入,都要找得到同目錄的 compute_sov。
# 有幾個名稱這支檔案本身沒用到(OPAQUE_DOMAINS、domain_matches 等),照樣匯入:
# 測試與既有呼叫端是以 measure.<名稱> 取用的,拿掉會讓它們壞掉。
sys.path.insert(0, str(Path(__file__).resolve().parent))
from compute_sov import (  # noqa: E402,F401
    OPAQUE_DOMAINS,
    build_document,
    domain_matches,
    domain_of,
    normalize_brand_domain,
    now_iso,
    rank_domains,
    score_answer,
    summarize,
    text_of,
)

# 粗估用的每次呼叫成本(USD)。帶檢索的呼叫成本以輸出 token 為大宗,
# 這裡刻意給區間中位數,只為了讓使用者在按下執行前有量級概念,不是帳單。
COST_PER_CALL = {"perplexity": 0.006, "openai": 0.012, "gemini": 0.004}

MEASUREMENT_CAVEAT = (
    "本結果為 API 代理量測。各引擎的消費者產品(ChatGPT、Perplexity、Gemini 網頁版)"
    "使用不同的系統提示與檢索管線,結果不等同使用者實際看到的答案。"
    "報告與對外溝通必須保留此註記。"
)


# --------------------------------------------------------------------------
# 引擎轉接層
#
# 各家 API 介面變動頻繁。刻意把每個引擎壓縮成一個小函式,
# 回傳統一的 {answer, citations, error} —— 壞掉時只需要修這一格。
# --------------------------------------------------------------------------

def ask_perplexity(query: str, key: str, model: str, timeout: float) -> dict:
    r = httpx.post(
        "https://api.perplexity.ai/chat/completions",
        headers={"Authorization": f"Bearer {key}"},
        json={"model": model, "messages": [{"role": "user", "content": query}]},
        timeout=timeout,
    )
    if r.status_code != 200:
        return {"error": f"HTTP {r.status_code}: {r.text[:200]}"}
    d = r.json()
    answer = text_of(d["choices"][0]["message"]["content"])
    cites = d.get("citations") or [s.get("url") for s in d.get("search_results", []) if s.get("url")]
    return {"answer": answer, "citations": [c for c in cites if c]}


def ask_openai(query: str, key: str, model: str, timeout: float) -> dict:
    r = httpx.post(
        "https://api.openai.com/v1/responses",
        headers={"Authorization": f"Bearer {key}"},
        json={"model": model, "input": query, "tools": [{"type": "web_search"}]},
        timeout=timeout,
    )
    if r.status_code != 200:
        return {"error": f"HTTP {r.status_code}: {r.text[:200]}"}
    d = r.json()
    answer, cites = [], []
    for item in d.get("output", []):
        for part in item.get("content", []) or []:
            if part.get("type") in ("output_text", "text"):
                answer.append(part.get("text", ""))
            for ann in part.get("annotations", []) or []:
                if ann.get("url"):
                    cites.append(ann["url"])
    return {"answer": "".join(answer), "citations": cites}


def ask_gemini(query: str, key: str, model: str, timeout: float) -> dict:
    r = httpx.post(
        f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
        # key 走 header,不走 query string。放在 URL 裡的話,任何帶到 URL 的
        # 例外訊息都會夾帶金鑰——實測 httpx.HTTPStatusError 的訊息長這樣:
        #   "Client error '400' for url 'https://...?key=AIza...'"
        # 而 run_sample() 的 catch-all 會把例外訊息寫進輸出 JSON,
        # 那個檔案是要交給客戶的。金鑰不該有機會走到那裡。
        headers={"x-goog-api-key": key},
        json={"contents": [{"parts": [{"text": query}]}],
              "tools": [{"google_search": {}}]},
        timeout=timeout,
    )
    if r.status_code != 200:
        return {"error": f"HTTP {r.status_code}: {r.text[:200]}"}
    d = r.json()
    cand = (d.get("candidates") or [{}])[0]
    answer = "".join(p.get("text", "") for p in cand.get("content", {}).get("parts", []))

    # Gemini 的 uri 不是出版商網址,是 vertexaisearch.cloud.google.com 的轉址包裝。
    # 只取 uri 的話,每一筆引用都會被算成 Google 的網域——brand_cited 永遠 False,
    # Share of Voice 全部塌成同一格。真正的來源在 web.domain(舊回應則落在 title)。
    cites, domains = [], []
    for c in cand.get("groundingMetadata", {}).get("groundingChunks", []):
        web = c.get("web") or {}
        uri = web.get("uri")
        if not uri:
            continue
        cites.append(uri)
        domains.append(normalize_brand_domain(web.get("domain") or web.get("title") or ""))
    return {"answer": answer, "citations": cites, "citation_domains": domains}


# 金鑰的形狀。錯誤訊息會被寫進輸出 JSON,而那個檔案會被交給客戶、貼進 issue,
# 所以在寫出去之前一律過濾一次。這是防禦縱深:正常路徑已經不把金鑰放進 URL 了,
# 但下一個人新增一個引擎、或是某個函式庫在例外裡夾帶請求細節時,這一層還在。
SECRET_RE = re.compile(
    r"(sk-[A-Za-z0-9_\-]{16,}"
    r"|pplx-[A-Za-z0-9]{16,}"
    r"|AIza[A-Za-z0-9_\-]{20,}"
    r"|(?<=key=)[A-Za-z0-9._\-]{16,}"
    r"|(?<=Bearer )[A-Za-z0-9._\-]{16,})"
)


def scrub(text: str) -> str:
    """把疑似金鑰換成佔位字串。寧可誤刪一段無害的長字串,也不要漏一把金鑰。"""
    return SECRET_RE.sub("[REDACTED]", text)


ENGINES = {
    "perplexity": {"fn": ask_perplexity, "env": "PERPLEXITY_API_KEY", "model": "sonar"},
    "openai":     {"fn": ask_openai,     "env": "OPENAI_API_KEY",     "model": "gpt-6-luna"},
    "gemini":     {"fn": ask_gemini,     "env": "GEMINI_API_KEY",     "model": "gemini-3.5-flash-lite"},
}


# --------------------------------------------------------------------------
# 量測
# --------------------------------------------------------------------------

def run_sample(engine: str, query: str, key: str, model: str, timeout: float,
               brand_domain: str, brand_names: list[str]) -> dict:
    cfg = ENGINES[engine]
    try:
        res = cfg["fn"](query, key, model, timeout)
    except Exception as exc:
        return {"error": scrub(f"{type(exc).__name__}: {exc}")}
    if "error" in res:
        return res
    # 引擎若自己給了權威網域(Gemini),score_answer 會用它,否則從 URL 推。
    return score_answer(res.get("answer"), res["citations"], brand_domain, brand_names,
                        citation_domains=res.get("citation_domains"))


def estimate(queries: list[str], engines: list[str], n: int) -> dict:
    per_engine = {e: len(queries) * n for e in engines}
    usd = sum(c * COST_PER_CALL.get(e, 0.01) for e, c in per_engine.items())
    return {"calls_per_engine": per_engine, "total_calls": sum(per_engine.values()),
            "estimated_usd": round(usd, 2),
            "basis": "每次呼叫成本為量級估算,非帳單。實際費用依各家計價與回答長度而定。"}


def main() -> int:
    ap = argparse.ArgumentParser(description="AEO 多引擎可見度量測")
    ap.add_argument("--queries", required=True, help="每行一個問題的文字檔")
    ap.add_argument("--brand-domain", required=True, help="例:example.com")
    ap.add_argument("--brand-names", default="", help="品牌名稱,逗號分隔(可含中英文)")
    ap.add_argument("--engines", default="perplexity,openai,gemini")
    ap.add_argument("-n", "--samples", type=int, default=3,
                    help="每題每引擎採樣次數。1 次沒有統計意義,建議至少 3。")
    ap.add_argument("--timeout", type=float, default=90.0)
    ap.add_argument("-o", "--out", default=None)
    ap.add_argument("--yes", action="store_true", help="跳過成本確認直接執行")
    args = ap.parse_args()

    queries = [q.strip() for q in Path(args.queries).read_text(encoding="utf-8").splitlines()
               if q.strip() and not q.startswith("#")]
    if not queries:
        print("query 檔是空的。", file=sys.stderr)
        return 1

    requested = [e.strip() for e in args.engines.split(",") if e.strip()]
    active, skipped = [], {}
    for e in requested:
        if e not in ENGINES:
            skipped[e] = "未知引擎"
        elif not os.environ.get(ENGINES[e]["env"]):
            skipped[e] = f"未設定 {ENGINES[e]['env']},已跳過"
        else:
            active.append(e)

    if skipped:
        for e, why in skipped.items():
            print(f"[跳過] {e}: {why}", file=sys.stderr)
    if not active:
        print("沒有可用的引擎。請設定至少一組 API key。", file=sys.stderr)
        return 1

    est = estimate(queries, active, args.samples)
    print(f"\n將執行 {est['total_calls']} 次呼叫,預估費用約 US${est['estimated_usd']}", file=sys.stderr)
    print(f"({len(queries)} 題 × {len(active)} 引擎 × {args.samples} 次採樣)\n", file=sys.stderr)
    if not args.yes:
        if input("繼續?[y/N] ").strip().lower() != "y":
            print("已取消。", file=sys.stderr)
            return 0

    # 使用者很自然會貼 https://www.example.com/ 進來。不正規化的話
    # 逐段比對會全數落空,引用率一路是 0,而且看起來像「真的沒被引用」。
    brand_domain = normalize_brand_domain(args.brand_domain)
    brand_names = [n.strip() for n in args.brand_names.split(",") if n.strip()]
    results = []
    for qi, q in enumerate(queries, 1):
        row = {"query": q, "engines": {}}
        for e in active:
            key = os.environ[ENGINES[e]["env"]]
            samples = [run_sample(e, q, key, ENGINES[e]["model"], args.timeout,
                                  brand_domain, brand_names)
                       for _ in range(args.samples)]
            row["engines"][e] = {"samples": samples, "summary": summarize(samples)}
            s = row["engines"][e]["summary"]
            print(f"[{qi}/{len(queries)}] {e:11} 引用率 {s.get('citation_rate','—')} "
                  f"提及率 {s.get('mention_rate','—')}  {q[:40]}", file=sys.stderr)
        results.append(row)

    out_doc = build_document(
        results=results, brand_domain=brand_domain, brand_domain_input=args.brand_domain,
        brand_names=brand_names, engines_used={e: ENGINES[e]["model"] for e in active},
        engines_skipped=skipped, samples_per_query_per_engine=args.samples,
        cost_estimate=est, caveat=MEASUREMENT_CAVEAT)

    out = Path(args.out) if args.out else Path(
        f"aeo-visibility-{brand_domain}-{datetime.now().strftime('%Y%m%d')}.json")
    out.write_text(json.dumps(out_doc, ensure_ascii=False, indent=2), encoding="utf-8")
    print(str(out.resolve()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
