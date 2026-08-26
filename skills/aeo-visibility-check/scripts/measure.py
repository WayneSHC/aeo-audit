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
"""

from __future__ import annotations

import argparse
import json
import os
import re
import statistics
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import httpx

# 粗估用的每次呼叫成本(USD)。帶檢索的呼叫成本以輸出 token 為大宗,
# 這裡刻意給區間中位數,只為了讓使用者在按下執行前有量級概念,不是帳單。
COST_PER_CALL = {"perplexity": 0.006, "openai": 0.012, "gemini": 0.004}

# 轉址包裝網域。這些不是真正的引用來源,計入 Share of Voice 只會製造假第一名。
# 出現在這裡代表該筆引用的真實來源抽不出來,寧可不計也不要記成 Google。
OPAQUE_DOMAINS = {
    "vertexaisearch.cloud.google.com",
    "grounding-api-redirect.googleusercontent.com",
}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def domain_of(url: str) -> str:
    try:
        host = urlparse(url).netloc.lower()
    except ValueError:
        return ""
    if host.startswith("www."):
        host = host[4:]
    return host.split(":")[0]


def domain_matches(cited: str, brand: str) -> bool:
    """網域比對必須逐段對齊,不能用子字串。

    用 `brand in cited` 會把 `myacme.com`、`acme.com.attacker.net` 都算成
    acme.com 被引用,直接灌水引用率——而引用率是這支工具的頭號指標。
    正確語意是「同一網域,或其子網域」。
    """
    if not cited or not brand:
        return False
    return cited == brand or cited.endswith("." + brand)


def normalize_brand_domain(raw: str) -> str:
    """把使用者可能貼進來的各種寫法收斂成純網域。

    接受 example.com / www.example.com / https://www.example.com/path 等寫法。
    """
    s = raw.strip().lower()
    if "//" in s:
        return domain_of(s)
    return domain_of("//" + s)


# --------------------------------------------------------------------------
# 引擎轉接層
#
# 各家 API 介面變動頻繁。刻意把每個引擎壓縮成一個小函式,
# 回傳統一的 {answer, citations, error} —— 壞掉時只需要修這一格。
# --------------------------------------------------------------------------

def text_of(content) -> str:
    """把 message.content 收斂成字串。

    Perplexity 的 content 可能是字串,也可能是 content chunk 陣列。
    拿到陣列時若直接當字串用,下游 `.lower()` 會拋 AttributeError,
    而那個位置不在 try 裡面——整批量測會在中途整個掛掉。
    """
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(
            c.get("text", "") if isinstance(c, dict) else str(c) for c in content)
    return "" if content is None else str(content)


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
    "openai":     {"fn": ask_openai,     "env": "OPENAI_API_KEY",     "model": "gpt-4.1"},
    "gemini":     {"fn": ask_gemini,     "env": "GEMINI_API_KEY",     "model": "gemini-2.5-flash"},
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

    answer = text_of(res.get("answer"))
    # 引擎若自己給了權威網域(Gemini)就用它,否則從 URL 推。
    supplied = res.get("citation_domains")
    raw = supplied if supplied is not None else [domain_of(u) for u in res["citations"]]
    domains = [d for d in raw if d and d not in OPAQUE_DOMAINS]
    lowered = answer.lower()

    return {
        "answer": answer,
        "answer_chars": len(answer),
        "citations": res["citations"],
        "cited_domains": domains,
        # 三種狀態要分開記:被引用(有連結)、僅被提及(無連結)、完全未出現。
        # 「提及但沒連結」是很常見也很可惜的狀態,合併統計會看不見。
        "brand_cited": any(domain_matches(d, brand_domain) for d in domains),
        "brand_mentioned": any(n.lower() in lowered for n in brand_names),
    }


def rank_domains(counter: Counter, top: int) -> list:
    """次數相同時以網域名排序,讓輸出可重現。

    `Counter.most_common()` 對同票數是依插入順序,而插入順序來自 `set` 的走訪,
    那受 PYTHONHASHSEED 影響——同一份資料跑兩次會得到不同的競品排名。
    對一個主打可稽核的工具來說,這種不穩定不能留。
    """
    return [list(x) for x in sorted(counter.items(), key=lambda kv: (-kv[1], kv[0]))[:top]]


def summarize(samples: list[dict]) -> dict:
    ok = [s for s in samples if "error" not in s]
    if not ok:
        return {"usable_samples": 0, "errors": [s["error"] for s in samples][:3]}
    cited = [1 if s["brand_cited"] else 0 for s in ok]
    mentioned = [1 if s["brand_mentioned"] else 0 for s in ok]
    return {
        "usable_samples": len(ok),
        "failed_samples": len(samples) - len(ok),
        "citation_rate": round(sum(cited) / len(ok), 3),
        "mention_rate": round(sum(mentioned) / len(ok), 3),
        # 變異數是判斷「這次的變化是真的改善還是雜訊」的唯一依據。
        "citation_stdev": round(statistics.pstdev(cited), 3) if len(ok) > 1 else 0.0,
        "share_of_voice": rank_domains(
            Counter(d for s in ok for d in set(s["cited_domains"])), 15),
    }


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

    all_domains = Counter(
        d for r in results for e in r["engines"].values()
        for s in e["samples"] if "error" not in s for d in set(s["cited_domains"]))

    out_doc = {
        "tool": "aeo-visibility-check",
        "schema_version": 1,
        "measured_at": now_iso(),
        "measurement_type": "proxy",
        "measurement_caveat":
            "本結果為 API 代理量測。各引擎的消費者產品(ChatGPT、Perplexity、Gemini 網頁版)"
            "使用不同的系統提示與檢索管線,結果不等同使用者實際看到的答案。"
            "報告與對外溝通必須保留此註記。",
        "brand_domain": brand_domain,
        "brand_domain_input": args.brand_domain,
        "brand_names": brand_names,
        "engines_used": {e: ENGINES[e]["model"] for e in active},
        "engines_skipped": skipped,
        "samples_per_query_per_engine": args.samples,
        "cost_estimate": est,
        "overall_share_of_voice": rank_domains(all_domains, 25),
        "results": results,
    }

    out = Path(args.out) if args.out else Path(
        f"aeo-visibility-{brand_domain}-{datetime.now().strftime('%Y%m%d')}.json")
    out.write_text(json.dumps(out_doc, ensure_ascii=False, indent=2), encoding="utf-8")
    print(str(out.resolve()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
