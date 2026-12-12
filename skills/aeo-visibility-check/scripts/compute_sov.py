#!/usr/bin/env python3
"""可見度量測的統計層:引用率、提及率、變異數、Share of Voice。

只用標準函式庫,不連網路,不讀環境變數。兩個入口共用這一份:

- measure.py(plugin 版):自己打 Perplexity / OpenAI / Gemini 的 API,
  把每次回答交給這裡的 score_answer() 與 summarize()。
- 命令列(Agensi 版):agent 透過平台工具取得回答、逐行存成 JSONL,
  再用 `compute_sov.py score` 算數字。工具輸出的正規化也在這裡。

方法論只能有一份實作。報告上的每個數字都從這裡出來,兩個版本才不會各算各的。

Usage:
  python3 compute_sov.py estimate --queries 20 --samples 3 \\
      --price chatgpt=0.0037 --price perplexity=0.0026
  python3 compute_sov.py score responses.jsonl --brand-domain example.com \\
      --brand-names "Example,Example Inc" -o result.json
"""

from __future__ import annotations

import argparse
import json
import math
import re
import statistics
import sys
import unicodedata
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

# 低於這個採樣數,引用率只是擲幾次硬幣的結果。
MIN_SAMPLES = 3

# 轉址包裝網域。這些不是真正的引用來源,計入 Share of Voice 只會製造假第一名。
# 出現在這裡代表該筆引用的真實來源抽不出來,寧可不計也不要記成 Google。
OPAQUE_DOMAINS = {
    "vertexaisearch.cloud.google.com",
    "grounding-api-redirect.googleusercontent.com",
}

# 引用來源的類別。報告要能回答「AI 引用的是論壇、影音、地圖還是新聞」,
# 光看網域排名看不出來。順序就是輸出的順序。
SOURCE_CATEGORY_LABELS = {
    "brand": "品牌官網",
    "forum": "論壇與問答",
    "social": "社群",
    "video": "影音",
    "maps": "地圖與商家",
    "news": "新聞媒體",
    "blog": "部落格",
    "vertical": "行業平台",
    "reference": "百科",
    "government": "政府與學術機構",
    "unclassified": "未分類",
}

# 只放確定存在的網域,比對規則和品牌網域相同(同網域或其子網域)。
# 只看網域、不看路徑:Gemini 只給網域,依路徑分類會讓同一個來源在不同引擎分到不同類。
# 因此 google.com 不分類(搜尋和地圖在網域層分不開)。
# 每個網域只能出現在一個類別,由測試把關;補表時看輸出的 overall_unclassified_domains。
SOURCE_CATEGORY_DOMAINS = {
    "forum": ("ptt.cc", "dcard.tw", "mobile01.com", "reddit.com", "zhihu.com", "quora.com"),
    "social": ("facebook.com", "instagram.com", "threads.net", "threads.com", "line.me",
               "linkedin.com", "x.com", "twitter.com"),
    "video": ("youtube.com", "youtu.be", "tiktok.com"),
    "maps": ("maps.google.com", "maps.app.goo.gl", "g.page"),
    "news": ("udn.com", "ltn.com.tw", "chinatimes.com", "ctee.com.tw", "ettoday.net", "setn.com",
             "cna.com.tw", "storm.mg", "tvbs.com.tw", "nownews.com", "ctwant.com",
             "mirrormedia.mg", "pts.org.tw", "news.yahoo.com", "businesstoday.com.tw",
             "bnext.com.tw", "cw.com.tw", "gvm.com.tw", "managertoday.com.tw", "technews.tw",
             "inside.com.tw", "ithome.com.tw"),
    # blog.udn.com 比 udn.com 長,最長比對會把它從新聞分出來。
    "blog": ("pixnet.net", "vocus.cc", "medium.com", "blogspot.com", "wordpress.com",
             "matters.town", "blog.udn.com"),
    "vertical": ("hhh.com.tw", "100.com.tw", "searchome.net", "pro360.com.tw", "tasker.com.tw"),
    "reference": ("wikipedia.org", "wikiwand.com", "baike.baidu.com"),
    "government": ("gov.tw", "edu.tw"),
}

CAVEAT = (
    "Proxy measurement. Answers were collected through API or tool calls, not from the "
    "consumer apps a signed-in person uses. Those apps apply different system prompts, "
    "retrieval pipelines, personalization and location, so these numbers are not what any "
    "one user sees. Keep this caveat in every report built from these numbers."
)


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# --------------------------------------------------------------------------
# 網域
# --------------------------------------------------------------------------

def domain_of(url: str) -> str:
    """網址的主機名:小寫,去掉 www.、結尾的點、帳號(@ 前面那段)和連接埠。

    照瀏覽器讀網址的規則切,讀成的主機要和點下去連到的主機一樣:
    - 要用 hostname,不能用 netloc 自己切:https://example.com@example.net/ 連到的是
      example.net,照 netloc 切會把 @ 前面的品牌網域當成主機。
    - http(s) 網址裡的反斜線,瀏覽器當成斜線:https://example.net\\@example.com/ 連到的是
      example.net,urlparse 照字面讀卻是 example.com。
    - 結尾的點(example.com.)是同一個主機。
    """
    try:
        host = urlparse(url.replace("\\", "/")).hostname or ""
    except ValueError:
        return ""
    if host.endswith("."):
        host = host[:-1]
    if host.startswith("www."):
        host = host[4:]
    return host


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


def parse_brand_domains(raw: str) -> list[str]:
    """逗號分隔的品牌網域 → 正規化、去掉重複的清單,順序照輸入。

    品牌常有不只一個網站(地區網域、產品網站),而 example.com.tw 不是 example.com
    的子網域,只給一個就會漏算引用。讀不出網域的項目直接報錯,不默默略過:
    少算一個網域,引用率就會被低估,而且報告上看不出來。
    """
    domains: list[str] = []
    for item in raw.split(","):
        if not item.strip():
            continue
        domain = normalize_brand_domain(item)
        if not domain:
            raise ValueError(f"cannot read a domain from {item.strip()!r}")
        if domain not in domains:
            domains.append(domain)
    if not domains:
        raise ValueError(f"cannot read a domain from {raw!r}")
    return domains


def classify_domain(domain: str, brands: list[str]) -> str:
    """網域 → SOURCE_CATEGORY_LABELS 的一個類別。

    品牌網域最先比對:品牌架在別人的平台上(例如痞客邦子網域)時,算品牌。
    其餘取最長的相符項目,結果和表的排列順序無關。
    """
    domain = (domain or "").lower()
    if any(domain_matches(domain, b) for b in brands):
        return "brand"
    best, best_len = "unclassified", 0
    for category, entries in SOURCE_CATEGORY_DOMAINS.items():
        for entry in entries:
            if len(entry) > best_len and domain_matches(domain, entry):
                best, best_len = category, len(entry)
    return best


def source_categories_of(domains: list[str], brands: list[str]) -> list[str]:
    """一筆回答引用到的類別,不重複,依 SOURCE_CATEGORY_LABELS 的順序。"""
    found = {classify_domain(d, brands) for d in domains}
    return [cat for cat in SOURCE_CATEGORY_LABELS if cat in found]


def text_of(content) -> str:
    """把回答內容收斂成字串。

    Perplexity 的 content 可能是字串,也可能是 content chunk 陣列。
    拿到陣列時若直接當字串用,下游 `.lower()` 會拋 AttributeError,
    整批量測會在中途整個掛掉。
    """
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(
            c.get("text", "") if isinstance(c, dict) else str(c) for c in content)
    return "" if content is None else str(content)


# 答案文字裡的引用標記。比對品牌提及之前先拿掉,只看本文。
# 2026-12-08 透過 Agensi 試跑:AnyAPI 的 Perplexity 答案在本文後面接參考式連結的定義行
# ([n]: 網址 "來源標題"),本文用 ([網域][n]) 標來源;OpenAI 的答案用 [網域](網址)。
# 不拿掉的話,來源標題裡的品牌名、網域裡的品牌字樣都會被算成提及,
# 「有引用、沒提及」也就永遠量不到。
_REF_DEFINITION = re.compile(r"^[ \t]*\[[^\]\n]+\]:[ \t]*<?https?://.*$",
                             re.MULTILINE | re.IGNORECASE)
_INLINE_LINK = re.compile(r"\[([^\]\n]*)\]\([ \t]*<?https?://[^)\n]*\)", re.IGNORECASE)
_REFERENCE_LINK = re.compile(r"\[([^\]\n]+)\]\[[^\]\n]*\]")
_BARE_URL = re.compile(r"https?://\S+", re.IGNORECASE)
# 連結文字只是網域或數字時,它是來源標記,不是本文。
_MARKER_TEXT = re.compile(r"^(?:\d+|(?:www\.)?(?:[a-z0-9-]+\.)+[a-z]{2,}(?:/\S*)?)$",
                          re.IGNORECASE)


def _keep_link_text(match) -> str:
    text = match.group(1).strip()
    return "" if _MARKER_TEXT.match(text) else text


def strip_citation_markup(text: str) -> str:
    """拿掉引用標記,只留本文:參考式連結的定義行、連結網址、只是網域的連結文字、裸網址。

    只用在提及比對,存下來的答案原文不動。連結文字是本文時(例如「範例記帳的價目表」)
    文字照留,照算提及。品牌名本身就是網域的(例如 Booking.com),只出現在連結文字裡時
    分不出是本文還是來源標記,一律當成來源標記,不算提及。
    """
    text = _REF_DEFINITION.sub("", text)
    text = _INLINE_LINK.sub(_keep_link_text, text)
    text = _REFERENCE_LINK.sub(_keep_link_text, text)
    return _BARE_URL.sub("", text)


# 答案文字裡的網址整段取到空白、引號、角括號、右括號或非 ASCII 字元為止(中文標點常緊接
# 在網址後面),再去掉結尾的英文標點和 Markdown 符號,主機名交給 domain_of,和來源清單同一套
# 讀法。整段一起取,夾在網址裡的另一個網址(網頁封存、轉址)就留在那段裡,不會另算一個連結。
# https 前面不能黏著英數字。
# 只有 scheme 不分大小寫:整個 pattern 加 re.IGNORECASE 的話,排除非 ASCII 的字元類別會因為
# İ、ı、Kelvin 符號、長 s 這些大小寫對應,連 i、k、s 都排除掉,主機名就被截斷。
_TEXT_URL = re.compile(r"(?<![A-Za-z0-9_-])(?i:https?)://[^\s<>\"'`)\u0080-\U0010ffff]+")
_URL_TRAILING = ".,;:!?*_~]}|"
# 主機名要整段合法才算,不能只取開頭合法的那段:主機名寫成 example.com,example.net 的網址,
# 只取開頭會算成連到品牌,瀏覽器讀到的主機卻不是品牌網域。
_HOST = re.compile(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)+")
# 主機名一路到網址結尾時,瀏覽器會繼續往後讀,讀到下一個空白、<、斜線、? 或 # 為止。
_AUTHORITY_REST = re.compile(r"[^\s</\\?#]*")
# 那段裡的句點(全形句點、中文句號瀏覽器也當成句點)後面接英數字,就是另一段網域名稱。
_NEXT_LABEL = re.compile(r"[.。．｡][A-Za-z0-9]")


def text_link_domains(text: str) -> list[str]:
    """答案本文自己寫出的連結(參考行、行內連結、裸網址)的網域,依首次出現順序、不重複。

    2026-12-09 透過 Agensi 實跑:AnyAPI 的 Perplexity 工具,citations 是搜尋結果(常常十個
    左右),答案只用到其中幾個,用到的寫在本文後面的參考行。只看 citations,答案沒用到的頁面
    也會算成引用(那次 60 筆答案,品牌在 citations 裡 30 筆,本文連到品牌 14 筆)。
    cloro 的 ChatGPT 答案本文不帶網址,來源另外放在 citationPills,這裡會是空的。

    主機名後面沒有斜線、? 或 # 時,網址在哪裡結束要看後面接什麼。瀏覽器可能讀成別的主機時,
    整個網址不算,不猜:後面那段有 @(前面那段變成帳號)、有句點接著另一段網域名稱、或主機名
    直接黏著文字(可能是國際化網域名稱的一部分)。中文標點、引號、所有格照算。那次實跑的
    232 個網址,主機名後面都有路徑,不受這條影響。
    """
    domains: list[str] = []
    for m in _TEXT_URL.finditer(text):
        url = m.group(0).rstrip(_URL_TRAILING)
        host = domain_of(url)
        if not host or not _HOST.fullmatch(host) or host in OPAQUE_DOMAINS:
            continue
        if not re.search(r"[/\\?#]", url.split("://", 1)[1]):
            rest = m.group(0)[len(url):] + _AUTHORITY_REST.match(text, m.end()).group(0)
            glued = (url == m.group(0) and rest != ""
                     and unicodedata.category(rest[0])[0] in "LMN")
            if "@" in rest or _NEXT_LABEL.search(rest) or glued:
                continue
        if host not in domains:
            domains.append(host)
    return domains


# --------------------------------------------------------------------------
# 單次回答 → 樣本
# --------------------------------------------------------------------------

def score_answer(answer, citations: list, brand_domain: str | list[str], brand_names: list[str],
                 citation_domains: list[str] | None = None) -> dict:
    """brand_domain 可以是一個網域,也可以是好幾個(引用任何一個都算品牌被引用)。"""
    answer = text_of(answer)
    brands = [brand_domain] if isinstance(brand_domain, str) else list(brand_domain)
    # 來源若自己給了權威網域(Gemini)就用它,否則從 URL 推。
    raw = citation_domains if citation_domains is not None else [domain_of(u) for u in citations]
    domains = [d for d in raw if d and d not in OPAQUE_DOMAINS]
    linked = text_link_domains(answer)
    lowered = strip_citation_markup(answer).lower()
    return {
        "answer": answer,
        "answer_chars": len(answer),
        "citations": citations,
        "cited_domains": domains,
        # 和 Share of Voice 同一口徑:只分類來源清單,不分類本文連結。
        "cited_source_categories": source_categories_of(domains, brands),
        "text_link_domains": linked,
        # 三種狀態要分開記:被引用(有連結)、僅被提及(無連結)、完全未出現。
        # 「提及但沒連結」是很常見也很可惜的狀態,合併統計會看不見。
        "brand_cited": any(domain_matches(d, b) for d in domains for b in brands),
        "brand_linked_in_text": any(domain_matches(d, b) for d in linked for b in brands),
        "brand_mentioned": any(n.lower() in lowered for n in brand_names),
    }


# --------------------------------------------------------------------------
# 樣本 → 統計
# --------------------------------------------------------------------------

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
    # 只看答案本文自己寫出的連結。沒有一筆答案的本文帶連結時(cloro 的 ChatGPT 答案就是),
    # 這一項量不到東西,次數和比率都記成 None,不記成 0。有的話,本文沒連結的答案照樣算在分母。
    has_text_links = any(s.get("text_link_domains") for s in ok)
    text_linked = sum(1 for s in ok if s.get("brand_linked_in_text"))
    return {
        "usable_samples": len(ok),
        "failed_samples": len(samples) - len(ok),
        # 報告寫「3 次有 2 次」用的次數,分母是 usable_samples。不讓 agent 從比率反推。
        "cited_samples": sum(cited),
        "mentioned_samples": sum(mentioned),
        "citation_rate": round(sum(cited) / len(ok), 3),
        "mention_rate": round(sum(mentioned) / len(ok), 3),
        # 變異數是判斷「這次的變化是真的改善還是雜訊」的唯一依據。
        "citation_stdev": round(statistics.pstdev(cited), 3) if len(ok) > 1 else 0.0,
        "share_of_voice": rank_domains(
            Counter(d for s in ok for d in set(s["cited_domains"])), 15),
        "text_linked_samples": text_linked if has_text_links else None,
        "text_link_rate": round(text_linked / len(ok), 3) if has_text_links else None,
        "text_link_share_of_voice": rank_domains(
            Counter(d for s in ok for d in set(s.get("text_link_domains", []))), 15),
        # 「n 次回答中有幾次引用到這一類」,分母是 usable_samples。有可用樣本時每個類別都列出,
        # 沒出現的記 0,前後比較時不會把「沒有這個類別」讀成「沒量」。全部失敗時,
        # 這一項和 cited_samples 等次數一樣不輸出。
        # 沒有這個欄位的舊樣本照樣在分母裡,只是不計入任何類別。
        "source_category_samples": _category_counts(ok),
    }


def _category_counts(samples: list[dict]) -> dict[str, int]:
    counts = Counter(c for s in samples for c in set(s.get("cited_source_categories", [])))
    return {cat: counts.get(cat, 0) for cat in SOURCE_CATEGORY_LABELS}


def _usable_samples(results: list[dict]) -> list[dict]:
    return [s for r in results for e in r["engines"].values()
            for s in e["samples"] if "error" not in s]


def overall_source_categories(results: list[dict]) -> dict:
    ok = _usable_samples(results)
    return {"usable_samples": len(ok), "samples": _category_counts(ok)}


def unclassified_domains(results: list[dict], brands: list[str], top: int = 15) -> list:
    """沒被分類的引用網域,依樣本數排序。補分類表時從這裡看缺了誰。

    不是網域的字串(Gemini 讀不出網域時退回的 title)補不進分類表,不列。
    """
    counter = Counter(
        d for s in _usable_samples(results) for d in set(s.get("cited_domains", []))
        if _HOST.fullmatch(d) and classify_domain(d, brands) == "unclassified")
    return rank_domains(counter, top)


def overall_share_of_voice(results: list[dict], top: int = 25,
                           field: str = "cited_domains") -> list:
    counter = Counter(
        d for r in results for e in r["engines"].values()
        for s in e["samples"] if "error" not in s for d in set(s.get(field, [])))
    return rank_domains(counter, top)


def build_document(*, results: list[dict], brand_domain: str, brand_domain_input: str,
                   brand_names: list[str], engines_used: dict, engines_skipped: dict,
                   samples_per_query_per_engine: int, cost_estimate, caveat: str,
                   brand_domains: list[str] | None = None) -> dict:
    return {
        "tool": "aeo-visibility-check",
        "schema_version": 1,
        "measured_at": now_iso(),
        "measurement_type": "proxy",
        "measurement_caveat": caveat,
        # brand_domain 留著給只讀單一網域的程式;完整清單在 brand_domains。
        "brand_domain": brand_domain,
        "brand_domains": brand_domains or [brand_domain],
        "brand_domain_input": brand_domain_input,
        "brand_names": brand_names,
        "engines_used": engines_used,
        "engines_skipped": engines_skipped,
        "samples_per_query_per_engine": samples_per_query_per_engine,
        "cost_estimate": cost_estimate,
        "overall_share_of_voice": overall_share_of_voice(results, 25),
        "overall_text_link_share_of_voice": overall_share_of_voice(results, 25, "text_link_domains"),
        "source_category_labels": dict(SOURCE_CATEGORY_LABELS),
        "overall_source_categories": overall_source_categories(results),
        "overall_unclassified_domains": unclassified_domains(
            results, brand_domains or [brand_domain]),
        "results": results,
    }


def estimate_cost(n_queries: int, samples: int, prices: dict[str, float]) -> dict:
    """呼叫次數與費用。單價由呼叫端帶入(Agensi 版取自執行前的報價),不寫死在這裡。"""
    per_engine = {e: n_queries * samples for e in prices}
    usd = sum(per_engine[e] * p for e, p in prices.items())
    out = {
        "queries": n_queries,
        "samples_per_query_per_engine": samples,
        "price_per_call_usd": dict(prices),
        "calls_per_engine": per_engine,
        "total_calls": sum(per_engine.values()),
        # 單次呼叫常常不到一美分,四捨五入到分位會把小規模試跑顯示成 0。
        "estimated_usd": round(usd, 4),
        "basis": "calls x per-call price as quoted before running; actual charges follow the platform's billing.",
    }
    if samples < MIN_SAMPLES:
        out["warning"] = (f"{samples} sample(s) per query per engine has little statistical "
                          f"meaning; use at least {MIN_SAMPLES}.")
    return out


# --------------------------------------------------------------------------
# 工具輸出正規化(Agensi 版)
#
# 平台工具的輸出格式由各家提供者決定,而且會變。原則是「認得的就抽,
# 認不得就明說」:認不得的回答記成失敗樣本並列出實際欄位,絕不當成
# 「沒被提及」默默拉低引用率。
# --------------------------------------------------------------------------

# 答案文字的欄位,依優先序。answer 排在 answerMarkdown 前面:品牌提及比對的是字面,
# markdown 記號不會讓它更準,只會多出雜訊。
ANSWER_KEYS = ("answer", "text", "answerMarkdown", "answer_markdown", "markdown", "output_text")

# 引用網址的欄位,依優先序。行內引用(citationPills)排第一:那是答案裡實際標出的
# 來源,語意對應 measure.py 取 OpenAI url_citation 的做法。sources 是「查過的來源」,
# 範圍較寬,只在沒有行內引用時才退回使用,並在樣本裡記下用的是哪個欄位。
# 2026-12-08 透過 Agensi 錄到的一筆 cloro 輸出裡,citationPills 的網址和 sources
# 完全一樣(含標 footnote 的),所以這個順序不保證比較窄:引用率算的是「列在答案的來源裡」。
CITATION_KEYS = ("citationPills", "citations", "sources", "search_results", "references")

# 平台或 MCP 常見的外殼。structuredContent 排在 content 前面:前者是物件本身,
# 後者通常只是同一份物件序列化成的文字。
WRAPPER_KEYS = ("structuredContent", "result", "output", "data", "response", "content")

URL_KEYS = ("url", "link", "href", "uri")


def _url_of(item) -> str | None:
    if isinstance(item, dict):
        item = next((item[k] for k in URL_KEYS if isinstance(item.get(k), str)), None)
    if isinstance(item, str) and item.strip().lower().startswith(("http://", "https://")):
        return item.strip()
    return None


def _citations(d: dict) -> tuple[list[str], str | None]:
    for key in CITATION_KEYS:
        items = d.get(key)
        if isinstance(items, list):
            urls = [u for u in (_url_of(x) for x in items) if u]
            if urls:
                return urls, key
    return [], None


def _block_text(value) -> str | None:
    """MCP 的 content 區塊 [{"type": "text", "text": "..."}] 串成一個字串。"""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        texts = [x["text"] for x in value if isinstance(x, dict) and isinstance(x.get("text"), str)]
        return "".join(texts) if texts else None
    return None


def _error_text(value) -> str:
    if isinstance(value, dict):
        value = value.get("message") or value.get("error") or json.dumps(value, ensure_ascii=False)
    return str(value)[:300]


def _json_container(text: str):
    if not text.lstrip().startswith(("{", "[")):
        return None
    try:
        inner = json.loads(text)
    except json.JSONDecodeError:
        return None
    return inner if isinstance(inner, (dict, list)) else None


def parse_tool_response(payload, _depth: int = 0) -> dict:
    """平台工具的原始輸出 → {answer, citations, citation_field} 或 {error}。"""
    if _depth > 6:
        return {"error": "tool output is nested too deeply to locate the answer"}

    if isinstance(payload, str):
        inner = _json_container(payload)
        if inner is None:
            return {"error": "tool output is plain text, not JSON, so the answer cannot be told "
                             "apart from its citations; save the tool result exactly as returned"}
        return parse_tool_response(inner, _depth + 1)

    if isinstance(payload, list):
        text = _block_text(payload)
        if text is None:
            return {"error": "tool output is a list without text blocks"}
        return parse_tool_response(text, _depth + 1)

    if not isinstance(payload, dict):
        return {"error": f"unrecognized tool output type: {type(payload).__name__}"}

    if payload.get("isError"):
        detail = _block_text(payload.get("content")) or _error_text(payload)
        return {"error": "tool reported an error: " + detail[:300]}

    answers = [(k, payload[k]) for k in ANSWER_KEYS if isinstance(payload.get(k), str)]
    if payload.get("error") and not answers:
        return {"error": "tool reported an error: " + _error_text(payload["error"])}

    for key, value in answers:
        if not value.strip():
            continue
        # 有些外殼把整份 JSON 序列化後塞在 text 裡(MCP 文字區塊就是這樣),先拆開。
        inner = _json_container(value)
        if inner is not None:
            return parse_tool_response(inner, _depth + 1)
        urls, field = _citations(payload)
        return {"answer": value, "citations": urls, "citation_field": field}
    if answers:
        return {"error": "tool returned an empty answer"}

    # 工具明說沒找到答案(AnyAPI 的 not_found:外層 status 是 succeeded,也不扣款)。
    # 這是失敗樣本,不是認不得的格式;說成後者,agent 會以為要手動補一份答案。
    if payload.get("found") is False:
        reason = payload.get("reason")
        detail = f", reason: {reason}" if isinstance(reason, str) and reason else ""
        return {"error": f"tool found no answer for this input (found: false{detail})"}

    # Agensi 的批次結果(一次報價包多次呼叫):results 裡每一項是一次呼叫。
    # 整批存成一筆會把多個樣本算成一個;說成認不得的格式,agent 會手動抄成一份答案。
    results = payload.get("results")
    if isinstance(results, list) and ("batch_id" in payload or payload.get("status") == "batch"):
        return {"error": f"tool output is a whole batch ({len(results)} uses), not one answer; "
                         "save each entry of results as its own sample"}

    for key in WRAPPER_KEYS:
        if payload.get(key) not in (None, "", [], {}):
            return parse_tool_response(payload[key], _depth + 1)

    keys = ", ".join(sorted(map(str, payload))) or "(none)"
    return {"error": f"could not find answer text in tool output (top-level keys: {keys})"}


# --------------------------------------------------------------------------
# JSONL → 結果
# --------------------------------------------------------------------------

class InputError(Exception):
    """responses 檔本身有問題。這不是某次回答失敗,不能當成失敗樣本吞掉。"""


def load_responses(path: Path) -> list[dict]:
    records = []
    with open(path, encoding="utf-8") as fh:
        for n, line in enumerate(fh, 1):
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError as exc:
                raise InputError(f"{path.name} line {n}: not valid JSON ({exc.msg})") from None
            if not isinstance(rec, dict):
                raise InputError(f"{path.name} line {n}: each line must be a JSON object")
            for field in ("query", "engine"):
                if not isinstance(rec.get(field), str) or not rec[field].strip():
                    raise InputError(f"{path.name} line {n}: missing '{field}'")
            records.append(rec)
    if not records:
        raise InputError(f"{path.name}: no records")
    return records


def _score_record(rec: dict, brand_domain: str | list[str], brand_names: list[str]) -> dict:
    if rec.get("error"):
        return {"error": _error_text(rec["error"])}
    if "response" not in rec:
        return {"error": "record has neither 'response' nor 'error'"}
    parsed = parse_tool_response(rec["response"])
    if "error" in parsed:
        return parsed
    sample = score_answer(parsed["answer"], parsed["citations"], brand_domain, brand_names)
    if parsed["citation_field"]:
        sample["citation_field"] = parsed["citation_field"]
    return sample


def score_records(records: list[dict], brand_domain: str | list[str],
                  brand_names: list[str]) -> list[dict]:
    rows: dict[str, dict] = {}
    for rec in records:
        query, engine = rec["query"].strip(), rec["engine"].strip()
        row = rows.setdefault(query, {"query": query, "engines": {}})
        cell = row["engines"].setdefault(engine, {"samples": []})
        cell["samples"].append(_score_record(rec, brand_domain, brand_names))
    for row in rows.values():
        for cell in row["engines"].values():
            cell["summary"] = summarize(cell["samples"])
    return list(rows.values())


# --------------------------------------------------------------------------
# 命令列
# --------------------------------------------------------------------------

def _count_text(summary: dict, key: str) -> str:
    """「2/3」:次數/可用樣本數。沒有這個次數時(全部失敗、本文沒有連結可量)印 -。"""
    value = summary.get(key)
    return "-" if value is None else f"{value}/{summary['usable_samples']}"


def _parse_price(text: str) -> tuple[str, float]:
    name, sep, value = text.partition("=")
    try:
        price = float(value)
    except ValueError:
        price = -1.0
    if not sep or not name.strip() or not math.isfinite(price) or price < 0:
        raise argparse.ArgumentTypeError(f"expected ENGINE=USD_PER_CALL, got {text!r}")
    return name.strip(), price


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Score collected AI answers for brand citation, mention and share of voice.")
    sub = ap.add_subparsers(dest="command", required=True)

    es = sub.add_parser("estimate", help="count calls and cost before collecting answers")
    es.add_argument("--queries", type=int, required=True, help="number of queries")
    es.add_argument("--samples", type=int, default=MIN_SAMPLES,
                    help=f"samples per query per engine (default {MIN_SAMPLES})")
    es.add_argument("--price", type=_parse_price, action="append", required=True,
                    metavar="ENGINE=USD", help="per-call price for one engine; repeat per engine")

    sc = sub.add_parser("score", help="score a JSONL file of collected answers")
    sc.add_argument("responses", help="JSONL, one object per answer: query, engine, and "
                                      "response (the tool output as returned) or error")
    sc.add_argument("--brand-domain", required=True,
                    help="e.g. example.com; comma-separated if the brand has several sites, "
                         "e.g. example.com,example.net")
    sc.add_argument("--brand-names", default="",
                    help="comma-separated brand names and aliases used to detect mentions")
    sc.add_argument("-o", "--out", default=None, help="output JSON path")

    args = ap.parse_args(argv)

    if args.command == "estimate":
        if args.queries < 1 or args.samples < 1:
            ap.error("--queries and --samples must be at least 1")
        print(json.dumps(estimate_cost(args.queries, args.samples, dict(args.price)), indent=2))
        return 0

    try:
        records = load_responses(Path(args.responses))
    except (InputError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    try:
        brand_domains = parse_brand_domains(args.brand_domain)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    brand_domain = brand_domains[0]
    brand_names = [n.strip() for n in args.brand_names.split(",") if n.strip()]
    if not brand_names:
        print("warning: no --brand-names given, so every mention_rate will be 0", file=sys.stderr)

    results = score_records(records, brand_domains, brand_names)
    tools: dict[str, set] = {}
    for rec in records:
        tools.setdefault(rec["engine"].strip(), set()).add(str(rec.get("tool") or "").strip())
    engines_used = {e: ", ".join(sorted(t - {""})) or "unspecified" for e, t in tools.items()}
    max_samples = max(len(c["samples"]) for r in results for c in r["engines"].values())

    doc = build_document(
        results=results, brand_domain=brand_domain, brand_domains=brand_domains,
        brand_domain_input=args.brand_domain,
        brand_names=brand_names, engines_used=engines_used, engines_skipped={},
        samples_per_query_per_engine=max_samples, cost_estimate=None, caveat=CAVEAT)

    out = Path(args.out) if args.out else Path(
        f"aeo-visibility-{brand_domain}-{datetime.now().strftime('%Y%m%d')}.json")
    out.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")

    for r in results:
        for engine, cell in r["engines"].items():
            s = cell["summary"]
            links = ("" if s.get("text_linked_samples") is None
                     else f"  text links {_count_text(s, 'text_linked_samples')}")
            print(f"{engine:11} cited {_count_text(s, 'cited_samples')}  mentioned "
                  f"{_count_text(s, 'mentioned_samples')}{links}  usable "
                  f"{s['usable_samples']}/{len(cell['samples'])}  {r['query'][:50]}",
                  file=sys.stderr)
    print(str(out.resolve()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
