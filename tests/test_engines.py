#!/usr/bin/env python3
"""三個引擎轉接層的解析測試。

真的打 API 要 key、要錢,而且結果不確定,CI 跑不了。但**回應格式是確定的**,
所以這裡用各家官方文件記載的結構做 fixture,只驗解析邏輯。

fixture 依據(2026-08 查核):
  Perplexity  https://docs.perplexity.ai/api-reference/chat-completions-post
              頂層 citations 與 search_results 並存;message.content 可能是
              字串,也可能是 content chunk 陣列。
  OpenAI      https://developers.openai.com/api/docs/guides/tools-web-search
              output[] 含 web_search_call 與 message 兩種 type;
              message.content[].annotations[] 的 type 是 url_citation,網址在 url。
  Gemini      https://ai.google.dev/gemini-api/docs/generate-content/google-search
              candidates[].groundingMetadata.groundingChunks[].web
              —— uri 是 vertexaisearch 轉址,真正的來源在 domain / title。

這些 fixture 不能保證各家沒有默默改格式,但可以保證「照文件寫的格式送進來時,
我們抽得出正確的東西」,以及日後改壞了會被抓到。
"""

from __future__ import annotations

import importlib.util
import json
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TARGET = ROOT / "skills" / "aeo-visibility-check" / "scripts" / "measure.py"


class FakeResponse:
    def __init__(self, payload, status: int = 200, text: str = "") -> None:
        self._payload = payload
        self.status_code = status
        self.text = text

    def json(self):
        return self._payload


def load_measure(payload, status: int = 200, text: str = ""):
    """載入 measure.py,並把 httpx.post 換成回傳固定 payload 的假物件。"""
    fake = types.ModuleType("httpx")
    captured: dict = {}

    def post(url, **kwargs):
        captured["url"] = url
        captured.update(kwargs)
        return FakeResponse(payload, status, text)

    fake.post = post
    sys.modules["httpx"] = fake
    spec = importlib.util.spec_from_file_location("measure_engines", TARGET)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod, captured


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


# --------------------------------------------------------------------------
# fixture:照官方文件記載的結構
# --------------------------------------------------------------------------

PERPLEXITY_STR = {
    "choices": [{"message": {"role": "assistant", "content": "台灣的例子是 Example 公司。"}}],
    "citations": ["https://www.example.com/about", "https://zh.wikipedia.org/wiki/X"],
    "search_results": [
        {"title": "About", "url": "https://www.example.com/about", "date": "2026-01-02"},
    ],
}

# content 也可能是 chunk 陣列——文件明講「string or an array of content chunks」。
PERPLEXITY_CHUNKS = {
    "choices": [{"message": {"content": [
        {"type": "text", "text": "台灣的例子是 "},
        {"type": "text", "text": "Example 公司。"},
    ]}}],
    "search_results": [{"title": "About", "url": "https://example.com/about"}],
}

OPENAI = {
    "output": [
        {"type": "web_search_call", "id": "ws_1", "status": "completed"},
        {"type": "message", "content": [{
            "type": "output_text",
            "text": "Example 公司成立於 2010 年。",
            "annotations": [
                {"type": "url_citation", "url": "https://www.example.com/history",
                 "title": "History", "start_index": 0, "end_index": 12},
                {"type": "url_citation", "url": "https://news.site/a", "title": "News",
                 "start_index": 13, "end_index": 20},
            ],
        }]},
    ],
}

GEMINI = {
    "candidates": [{
        "content": {"parts": [{"text": "Example 公司成立於 2010 年。"}]},
        "groundingMetadata": {
            "webSearchQueries": ["example 公司"],
            "groundingChunks": [
                {"web": {"uri": "https://vertexaisearch.cloud.google.com/grounding-api-redirect/AbC",
                         "title": "example.com", "domain": "example.com"}},
                {"web": {"uri": "https://vertexaisearch.cloud.google.com/grounding-api-redirect/XyZ",
                         "title": "aljazeera.com", "domain": "aljazeera.com"}},
            ],
        },
    }],
}

# 舊版回應沒有 domain,只有 title。title 實務上放的就是網域。
GEMINI_NO_DOMAIN = {
    "candidates": [{
        "content": {"parts": [{"text": "答案"}]},
        "groundingMetadata": {"groundingChunks": [
            {"web": {"uri": "https://vertexaisearch.cloud.google.com/grounding-api-redirect/Q",
                     "title": "example.com"}},
        ]},
    }],
}


RECORDED_DIR = ROOT / "tests" / "fixtures" / "engines"

# 錄下來的真實回應要驗什麼。不能寫死答案內容——那是模型生成的,每次都不同。
# 能驗的是**結構不變量**:抽得出答案、引用是網址、不透明的轉址網域沒有混進來。
# 這些正是手寫 fixture 驗不到的部分,因為手寫 fixture 的形狀是我們自己假設的。
RECORDED_ADAPTERS = {
    "perplexity": ("ask_perplexity", "sonar"),
    "openai": ("ask_openai", "gpt-6-luna"),
    "gemini": ("ask_gemini", "gemini-3.5-flash-lite"),
}


def check_recorded(c: "Checker") -> int:
    """驗證真實錄製的回應。沒錄過就跳過,不算失敗——錄製需要 API key,CI 跑不了。"""
    found = 0
    for name, (fn_name, model) in RECORDED_ADAPTERS.items():
        path = RECORDED_DIR / f"{name}.json"
        if not path.exists():
            continue
        found += 1
        payload = json.loads(path.read_text(encoding="utf-8"))
        m, _ = load_measure(payload)
        r = getattr(m, fn_name)("q", "k", model, 10)

        c.false(f"[真實 {name}] 解析未回報錯誤", "error" in r)
        c.true(f"[真實 {name}] 抽得出非空答案",
               isinstance(r.get("answer"), str) and r["answer"].strip())
        c.true(f"[真實 {name}] citations 是清單", isinstance(r.get("citations"), list))
        c.true(f"[真實 {name}] 每筆引用都是網址",
               all(isinstance(u, str) and u.startswith("http") for u in r.get("citations", [])))

        # 端到端:真實回應跑完整條 run_sample,確認不透明網域沒有混進 SoV。
        # 這是 Gemini 轉址那個 bug 的實際危害面,必須用真實資料守住。
        s = m.run_sample(name, "q", "k", model, 10, "example.com", ["Example"])
        c.false(f"[真實 {name}] run_sample 未回報錯誤", "error" in s)
        c.false(f"[真實 {name}] 不透明轉址網域沒有混進 SoV",
                any(d in m.OPAQUE_DOMAINS for d in s.get("cited_domains", [])))
        c.true(f"[真實 {name}] SoV 網域都不含 scheme 或路徑",
               all("/" not in d for d in s.get("cited_domains", [])))

        if name == "gemini":
            c.true("[真實 gemini] 有回報 citation_domains", "citation_domains" in r)
            c.false("[真實 gemini] 權威網域不是 vertexaisearch 轉址",
                    any("vertexaisearch" in d for d in r.get("citation_domains", [])))
    return found


def main() -> int:
    c = Checker()

    # ---- Perplexity ----------------------------------------------------
    m, cap = load_measure(PERPLEXITY_STR)
    r = m.ask_perplexity("q", "k", "sonar", 10)
    c.eq("Perplexity 打對端點", cap["url"], "https://api.perplexity.ai/chat/completions")
    c.eq("Perplexity 帶 Bearer", cap["headers"]["Authorization"], "Bearer k")
    c.eq("Perplexity 取出答案", r["answer"], "台灣的例子是 Example 公司。")
    c.eq("Perplexity 優先用 citations", r["citations"],
         ["https://www.example.com/about", "https://zh.wikipedia.org/wiki/X"])

    m, _ = load_measure(PERPLEXITY_CHUNKS)
    r = m.ask_perplexity("q", "k", "sonar", 10)
    c.eq("Perplexity content 為陣列時串接成字串", r["answer"], "台灣的例子是 Example 公司。")
    c.eq("Perplexity 無 citations 時退回 search_results", r["citations"],
         ["https://example.com/about"])

    m, _ = load_measure({}, status=401, text="unauthorized")
    r = m.ask_perplexity("q", "bad", "sonar", 10)
    c.true("Perplexity 非 200 回報 error", "error" in r)
    c.true("error 帶狀態碼", "401" in r["error"])

    # ---- OpenAI --------------------------------------------------------
    m, cap = load_measure(OPENAI)
    r = m.ask_openai("q", "k", "gpt-6-luna", 10)
    c.eq("OpenAI 打 Responses 端點", cap["url"], "https://api.openai.com/v1/responses")
    c.eq("OpenAI 有帶 web_search 工具", cap["json"]["tools"], [{"type": "web_search"}])
    c.eq("OpenAI 取出答案", r["answer"], "Example 公司成立於 2010 年。")
    c.eq("OpenAI 從 annotations 抽網址", r["citations"],
         ["https://www.example.com/history", "https://news.site/a"])
    # web_search_call 沒有 content 欄位,不能讓它把整個解析弄爆。
    c.eq("OpenAI 略過 web_search_call 項目", len(r["citations"]), 2)

    # ---- Gemini:這裡是這次查核抓到的實質缺陷 ---------------------------
    m, cap = load_measure(GEMINI)
    r = m.ask_gemini("q", "k", "gemini-3.5-flash-lite", 10)
    c.eq("Gemini 取出答案", r["answer"], "Example 公司成立於 2010 年。")
    c.true("Gemini 另外回報權威網域", "citation_domains" in r)
    c.eq("Gemini 網域取自 web.domain 而非轉址 uri",
         r["citation_domains"], ["example.com", "aljazeera.com"])
    c.true("Gemini 的 uri 確實是轉址包裝(fixture 前提成立)",
           all("vertexaisearch" in u for u in r["citations"]))

    m, _ = load_measure(GEMINI_NO_DOMAIN)
    r = m.ask_gemini("q", "k", "gemini-3.5-flash-lite", 10)
    c.eq("Gemini 無 domain 欄位時退回 title", r["citation_domains"], ["example.com"])

    # ---- 端到端:轉址網域絕不能被算成品牌被引用或佔進 SoV ---------------
    m, _ = load_measure(GEMINI)
    s = m.run_sample("gemini", "q", "k", "gemini-3.5-flash-lite", 10, "example.com", ["Example"])
    c.true("Gemini 能正確判定品牌被引用", s["brand_cited"])
    c.eq("SoV 記的是真實來源", sorted(s["cited_domains"]), ["aljazeera.com", "example.com"])
    c.false("轉址網域沒有混進 SoV",
            any("vertexaisearch" in d for d in s["cited_domains"]))

    # 假設某天 domain 與 title 都沒有,只剩轉址 uri:寧可不計,不能記成 Google。
    m, _ = load_measure({"candidates": [{
        "content": {"parts": [{"text": "答案"}]},
        "groundingMetadata": {"groundingChunks": [
            {"web": {"uri": "https://vertexaisearch.cloud.google.com/x"}}]},
    }]})
    s = m.run_sample("gemini", "q", "k", "gemini-3.5-flash-lite", 10, "example.com", [])
    c.eq("抽不出真實來源時該筆不計入", s["cited_domains"], [])
    c.false("也不會誤判成品牌被引用", s["brand_cited"])

    # ---- 端到端:Perplexity 的一般情況 ----------------------------------
    m, _ = load_measure(PERPLEXITY_STR)
    s = m.run_sample("perplexity", "q", "k", "sonar", 10, "example.com", ["Example"])
    c.true("Perplexity 判定品牌被引用", s["brand_cited"])
    c.true("Perplexity 判定品牌被提及", s["brand_mentioned"])
    c.eq("www 前綴已收斂", sorted(s["cited_domains"]), ["example.com", "zh.wikipedia.org"])

    # content 是陣列時,run_sample 不能在 answer.lower() 炸掉。
    m, _ = load_measure(PERPLEXITY_CHUNKS)
    s = m.run_sample("perplexity", "q", "k", "sonar", 10, "example.com", ["Example"])
    c.true("content 為陣列時整批量測不中斷", "error" not in s)
    c.true("陣列 content 仍能判定提及", s["brand_mentioned"])

    # ---- 網路例外必須降級成單筆錯誤,不能中斷整批 -----------------------
    m, _ = load_measure(PERPLEXITY_STR)

    def boom(*a, **k):
        raise RuntimeError("connection reset")

    sys.modules["httpx"].post = boom
    s = m.run_sample("perplexity", "q", "k", "sonar", 10, "example.com", [])
    c.true("網路例外降級為單筆 error", "error" in s)
    c.true("error 保留例外型別", "RuntimeError" in s["error"])

    # ---- 真實錄製的回應(有錄才驗) --------------------------------------
    n = check_recorded(c)
    if n:
        print(f"含 {n} 個真實錄製的引擎回應")
    else:
        print("尚未錄製真實回應(tests/fixtures/engines/ 是空的)。"
              "以上只驗證了『照官方文件的格式送進來時解析得對』,"
              "驗不到文件與實作的落差。錄製方式見 tests/record_engine_fixtures.py。")

    print(f"通過 {c.passed} 項")
    for f in c.failed:
        print(f"  FAIL  {f}")
    if c.failed:
        print(f"\n失敗 {len(c.failed)} 項")
        return 1
    print("全部通過")
    return 0


if __name__ == "__main__":
    sys.exit(main())
