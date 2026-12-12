#!/usr/bin/env python3
"""compute_sov.py 的離線測試(僅用標準函式庫)。

compute_sov.py 是可見度量測的統計層,plugin 版(measure.py 自己打 API)與
Agensi 版(由 agent 透過平台工具取得回答,存成 JSONL 再交給它算)共用同一份。

Agensi 版多了一層「把工具輸出正規化」。這一層的 fixture 是**依工具說明合成的**,
不是實際錄製:cloro 的 ChatGPT 工具說明列出 text / sources / citationPills /
entities,AnyAPI 的 Perplexity 工具列出 answer / answerMarkdown / citations。
真實輸出可能多包一層或換欄位名,所以正規化的設計原則是「認不得就明說認不得」,
寧可把該筆記成失敗樣本,也不要把它當成「沒被提及」默默拉低引用率。
"""

from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TARGET = ROOT / "skills" / "aeo-visibility-check" / "scripts" / "compute_sov.py"
# 平台工具的真實輸出(每個檔案是一次工具呼叫的原始結果)。有錄才驗。
RECORDED_DIR = ROOT / "tests" / "fixtures" / "agensi"


def load():
    spec = importlib.util.spec_from_file_location("compute_sov", TARGET)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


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


# 依 cloro「ChatGPT answer with web search」工具說明合成。
CLORO_LIKE = {
    "text": "For freelancers in Taiwan, Example Books is a popular choice. Acme Ledger is another.",
    "sources": [
        {"url": "https://www.example.com/pricing", "title": "Example Books pricing"},
        {"url": "https://acme.io/blog/x", "title": "Acme"},
        {"url": "https://news.site/review", "title": "Review"},
    ],
    "citationPills": [
        {"url": "https://www.example.com/pricing", "title": "example.com"},
        {"url": "https://news.site/review", "title": "news.site"},
    ],
    "entities": [{"name": "Example Books", "type": "product"}],
}

# 依 AnyAPI「Perplexity Search」工具說明合成。
PPLX_LIKE = {
    "prompt": "best accounting software for freelancers in Taiwan",
    "answer": "Acme Ledger and Example Books are commonly recommended [1][2].",
    "answerMarkdown": "**Acme Ledger** and **Example Books** are commonly recommended [1][2].",
    "citations": ["https://acme.io/pricing", "https://blog.example.com/compare"],
}


def check_parse(c: Checker, m) -> None:
    r = m.parse_tool_response(CLORO_LIKE)
    c.eq("cloro:答案取自 text", r.get("answer"), CLORO_LIKE["text"])
    # citationPills 照說明是答案裡的行內引用,語意對應 measure.py 取 OpenAI url_citation 的做法。
    # 實錄裡它可能和 sources 列一樣的網址;這裡只驗優先序。
    c.eq("cloro:引用優先取 citationPills", r.get("citations"),
         ["https://www.example.com/pricing", "https://news.site/review"])
    c.eq("cloro:記錄引用取自哪個欄位", r.get("citation_field"), "citationPills")

    r = m.parse_tool_response(PPLX_LIKE)
    c.eq("Perplexity:答案取 answer 而非 answerMarkdown", r.get("answer"), PPLX_LIKE["answer"])
    c.eq("Perplexity:引用取 citations", r.get("citations"), PPLX_LIKE["citations"])

    r = m.parse_tool_response({"text": "x", "citationPills": [],
                               "sources": [{"url": "https://a.com/p"}]})
    c.eq("沒有行內引用時退回 sources", r.get("citations"), ["https://a.com/p"])
    c.eq("退回時如實記錄欄位", r.get("citation_field"), "sources")

    r = m.parse_tool_response({"answer": "No sources at all."})
    c.false("沒有任何引用欄位仍是可用樣本", "error" in r)
    c.eq("沒有引用欄位時引用為空", r.get("citations"), [])

    r = m.parse_tool_response({"answer": "x", "citations": ["[1]", "", None, "https://ok.com"]})
    c.eq("非網址的引用項目被濾掉", r.get("citations"), ["https://ok.com"])

    # MCP 的工具結果常見兩種外殼:content 文字區塊(內含 JSON 字串)與 structuredContent。
    wrapped = {"content": [{"type": "text", "text": json.dumps(PPLX_LIKE)}], "isError": False}
    c.eq("拆得開 MCP content 文字外殼", m.parse_tool_response(wrapped).get("answer"),
         PPLX_LIKE["answer"])
    c.eq("拆得開 structuredContent 外殼",
         m.parse_tool_response({"structuredContent": CLORO_LIKE}).get("citation_field"),
         "citationPills")
    c.eq("拆得開 result 外殼", m.parse_tool_response({"result": PPLX_LIKE}).get("answer"),
         PPLX_LIKE["answer"])
    c.eq("整筆是 JSON 字串也能解析", m.parse_tool_response(json.dumps(CLORO_LIKE)).get("answer"),
         CLORO_LIKE["text"])

    r = m.parse_tool_response({"isError": True, "content": [{"type": "text", "text": "quota exceeded"}]})
    c.true("isError 記為失敗樣本", "error" in r)
    c.true("失敗原因保留原文", "quota exceeded" in r.get("error", ""))

    r = m.parse_tool_response({"error": {"message": "rate limited"}})
    c.true("工具回報 error 記為失敗樣本", "rate limited" in r.get("error", ""))

    # 認不得的格式:必須明說,而且要列出拿到了哪些欄位,讓人知道怎麼對應。
    r = m.parse_tool_response({"foo": "bar", "baz": [1]})
    c.true("認不得的格式記為失敗樣本", "error" in r)
    c.true("失敗原因列出實際欄位", "foo" in r.get("error", "") and "baz" in r.get("error", ""))

    r = m.parse_tool_response("ChatGPT says hello")
    c.true("非 JSON 的純文字不當成答案", "error" in r)


def check_scoring(c: Checker, m) -> None:
    records = [
        {"query": "q1", "engine": "chatgpt", "tool": "cloro", "response": CLORO_LIKE},
        {"query": "q1", "engine": "chatgpt", "tool": "cloro",
         "response": {"text": "Acme Ledger is good.", "citationPills": [{"url": "https://acme.io"}]}},
        {"query": "q1", "engine": "perplexity", "tool": "anyapi", "response": PPLX_LIKE},
        {"query": "q1", "engine": "perplexity", "tool": "anyapi", "error": "tool timeout"},
        {"query": "q2", "engine": "chatgpt", "tool": "cloro",
         "response": {"text": "Example Books is fine.",
                      "citationPills": [{"url": "https://myexample.com/x"}]}},
    ]
    results = m.score_records(records, "example.com", ["Example Books"])

    c.eq("依首次出現順序分組題目", [r["query"] for r in results], ["q1", "q2"])
    c.eq("依首次出現順序分組引擎", list(results[0]["engines"]), ["chatgpt", "perplexity"])

    s = results[0]["engines"]["chatgpt"]["summary"]
    c.eq("q1/chatgpt 引用率 1/2", s["citation_rate"], 0.5)
    c.eq("q1/chatgpt 提及率 1/2", s["mention_rate"], 0.5)

    s = results[0]["engines"]["perplexity"]["summary"]
    c.eq("失敗樣本不進分母", s["usable_samples"], 1)
    c.eq("失敗樣本另外記數", s["failed_samples"], 1)
    c.eq("子網域算品牌被引用", s["citation_rate"], 1.0)

    s = results[1]["engines"]["chatgpt"]["summary"]
    c.eq("前綴相似的網域不算被引用", s["citation_rate"], 0.0)
    c.eq("沒被引用但被提及要分開記", s["mention_rate"], 1.0)

    first = results[0]["engines"]["chatgpt"]["samples"][0]
    c.eq("樣本保留引用欄位來源", first.get("citation_field"), "citationPills")
    c.eq("錯誤樣本保留原因", results[0]["engines"]["perplexity"]["samples"][1],
         {"error": "tool timeout"})

    c.eq("整體 SoV 每次回答同網域只計一次,同票以網域名排序",
         m.overall_share_of_voice(results, 25),
         [["acme.io", 2], ["blog.example.com", 1], ["example.com", 1],
          ["myexample.com", 1], ["news.site", 1]])

    est = m.estimate_cost(20, 3, {"chatgpt": 0.0037, "perplexity": 0.0026})
    c.eq("總呼叫次數 = 題數 × 採樣數 × 工具數", est["total_calls"], 120)
    c.eq("各工具呼叫次數", est["calls_per_engine"], {"chatgpt": 60, "perplexity": 60})
    c.eq("預估金額保留到小數四位(單次不到一美分)", est["estimated_usd"], 0.378)
    c.false("採樣 3 次不加警語", est.get("warning"))
    c.true("採樣少於 3 次要加警語", m.estimate_cost(5, 1, {"chatgpt": 0.0037}).get("warning"))


def check_mentions(c: Checker, m) -> None:
    """提及只看答案本文,不看引用標記。

    2026-12-08 透過 Agensi 試跑時,AnyAPI 的 Perplexity 答案在本文後面接參考式連結的
    定義行([n]: 網址 "來源標題"),本文裡用 ([網域][n]) 標出來源。這些字也被拿去比對
    品牌名:來源標題裡有品牌名就算提及;答案只要引用品牌網域,網域裡的字樣也會對上
    品牌名,「有引用、沒提及」就永遠量不到。OpenAI 的答案則用 [網域](網址) 標來源。
    """
    names = ["Example", "範例"]

    answer = ("常見選擇有兩類，一是雲端記帳軟體。([review.site][1])\n\n"
              "[1]: https://review.site/compare \"記帳軟體比較：Acme Ledger、範例記帳\"\n")
    s = m.score_answer(answer, ["https://review.site/compare"], "example.com", names)
    c.false("參考來源標題裡的品牌名不算提及", s["brand_mentioned"])
    c.eq("樣本保留原始答案,不刪標記", s["answer"], answer)

    answer = ("月租方案從每月 700 元起。([app.example.com][1])\n\n"
              "[1]: https://app.example.com/pricing \"Pricing\"\n")
    s = m.score_answer(answer, ["https://app.example.com/pricing"], "example.com", names)
    c.true("網域標記的那筆確實被引用", s["brand_cited"])
    c.false("網域標記裡的品牌字樣不算提及(量得到有引用、沒提及)", s["brand_mentioned"])

    s = m.score_answer("月租 700 元([example.com](https://example.com/p?utm_source=openai))。",
                       ["https://example.com/p"], "example.com", names)
    c.false("連結文字只是網域時不算提及", s["brand_mentioned"])

    s = m.score_answer("詳見 https://www.example.com/pricing 。", [], "example.com", names)
    c.false("裸網址裡的品牌字樣不算提及", s["brand_mentioned"])

    s = m.score_answer("可以參考[範例記帳的價目表](https://example.com/p)。",
                       ["https://example.com/p"], "example.com", names)
    c.true("連結文字是本文時照算提及", s["brand_mentioned"])

    s = m.score_answer("範例記帳最便宜。([review.site][1])\n\n"
                       "[1]: https://review.site/x \"比較\"\n", [], "example.com", names)
    c.true("本文提到品牌時,有標記也照算提及", s["brand_mentioned"])

    s = m.score_answer("Example Books is commonly recommended [1][2].", [], "example.com",
                       ["Example Books"])
    c.true("數字引用標記不影響本文的提及", s["brand_mentioned"])


# AnyAPI 找不到答案時的實際外殼(2026-12-08 試跑錄到,job_id 換成假的)。
# 外層 status 是 succeeded,沒有扣款;真正的訊號是內層的 found: false。
ANYAPI_NOT_FOUND = {
    "tool_name": "AnyAPI Perplexity Search", "job_id": "00000000-0000-0000-0000-000000000000",
    "tool_id": "anyapi:perplexity.search", "status": "succeeded", "charged_usd": 0, "files": [],
    "data": {"data": None, "found": False, "reason": "not_found",
             "reasonDetail": {"message": "The source returned nothing for this input. "
                                         "A not-found answer is not billed."}},
}


def check_not_found(c: Checker, m) -> None:
    r = m.parse_tool_response(ANYAPI_NOT_FOUND)
    c.true("found=false 記為失敗樣本", "error" in r)
    err = r.get("error", "")
    c.true("失敗原因說明是工具沒找到答案", err.startswith("tool found no answer"))
    c.true("失敗原因保留 reason", "not_found" in err)
    # 「認不得的格式」會讓 agent 照 SKILL.md 手動補答案,但這種結果根本沒有答案。
    c.false("不能說成認不得的格式", "could not find answer text" in err)

    results = m.score_records(
        [{"query": "q", "engine": "perplexity", "tool": "anyapi", "response": ANYAPI_NOT_FOUND},
         {"query": "q", "engine": "perplexity", "tool": "anyapi", "response": PPLX_LIKE}],
        "example.com", ["Example Books"])
    s = results[0]["engines"]["perplexity"]["summary"]
    c.eq("沒找到答案的樣本不進分母", s["usable_samples"], 1)
    c.eq("沒找到答案的樣本記為失敗", s["failed_samples"], 1)


# Agensi 批次(quote_tool 的 requests)的外殼,照 2026-12-08 實際拿到的形狀縮短,job_id 換成假的。
# results 裡每一項是一次呼叫,項目裡的 data 和單次呼叫的 data 一樣。
BATCH_CLORO_USE = {
    "use": 1, "job_id": "00000000-0000-0000-0000-000000000001",
    "tool_id": "cloro.ai-search.chatgpt.scrape", "status": "succeeded", "files": [],
    "data": {"result": {"text": "Example Books 適合五人以下的團隊。",
                        "sources": [{"url": "https://news.site/review", "label": "評測",
                                     "footnote": False, "position": 1}],
                        "citationPills": [{"url": "https://www.example.com/pricing",
                                           "domain": "example.com", "position": 2}]},
             "success": True},
}
BATCH_ANYAPI_USE = {
    "use": 2, "job_id": "00000000-0000-0000-0000-000000000002",
    "tool_id": "anyapi:perplexity.search", "status": "succeeded", "files": [],
    "data": {"data": {"answer": "常見的選擇有 Acme Ledger。([news.site][1])\n\n"
                                "[1]: https://news.site/review \"評測\"\n",
                      "prompt": "q",
                      "citations": [{"url": "https://news.site/review", "title": "評測",
                                     "snippet": "…"}]},
             "found": True},
}
WHOLE_BATCH = {
    "status": "batch", "batch_id": "00000000-0000-0000-0000-000000000000",
    "tool_name": "ChatGPT answer with web search", "uses": 2, "done": 2, "failed": 0,
    "pending": 0, "message": "All 2 uses finished.",
    "results": [BATCH_CLORO_USE, dict(BATCH_CLORO_USE, use=2)],
}


def check_batch(c: Checker, m) -> None:
    r = m.parse_tool_response(BATCH_CLORO_USE)
    c.eq("批次裡的單次結果(cloro):答案取自 text", r.get("answer"),
         BATCH_CLORO_USE["data"]["result"]["text"])
    c.eq("批次裡的單次結果(cloro):引用取自 citationPills", r.get("citations"),
         ["https://www.example.com/pricing"])
    r = m.parse_tool_response(BATCH_ANYAPI_USE)
    c.eq("批次裡的單次結果(AnyAPI):引用取自 citations", r.get("citations"),
         ["https://news.site/review"])

    # 整批存成一筆,會把多個樣本當成一個。要明講,不能說成認不得的格式:
    # 照 SKILL.md,agent 遇到後者會手動抄一份答案,那就只剩一個樣本。
    r = m.parse_tool_response(WHOLE_BATCH)
    err = r.get("error", "")
    c.true("整批存成一筆:記為失敗", "error" in r)
    c.true("整批存成一筆:錯誤說明是整批", "whole batch" in err)
    c.true("整批存成一筆:錯誤寫出有幾次呼叫", "2 uses" in err)
    c.false("整批存成一筆:不能說成認不得的格式", "could not find answer text" in err)

    # SKILL.md 第 4 步的短格式:只存答案全文和引用網址。Perplexity 沒引用任何頁面時清單是空的。
    s = m.score_records(
        [{"query": "q", "engine": "perplexity", "tool": "anyapi",
          "response": {"answer": "Example Books 最便宜。", "citations": []}}],
        "example.com", ["Example Books"])[0]["engines"]["perplexity"]["summary"]
    c.eq("短格式、沒有引用:照算可用樣本", s["usable_samples"], 1)
    c.eq("短格式、沒有引用:引用率是 0", s["citation_rate"], 0.0)
    c.eq("短格式、沒有引用:提及照算", s["mention_rate"], 1.0)


def check_recorded(c: Checker, m) -> int:
    """真實錄製的工具輸出。合成 fixture 只能證明「照說明的格式送進來時解析得對」,
    驗不到說明與實際輸出的落差;這一段就是補那個落差的地方。"""
    found = 0
    for path in sorted(RECORDED_DIR.glob("*.json")):
        found += 1
        r = m.parse_tool_response(json.loads(path.read_text(encoding="utf-8")))
        c.false(f"[實錄 {path.stem}] 解析未回報錯誤({r.get('error', '')})", "error" in r)
        c.true(f"[實錄 {path.stem}] 抽得出非空答案",
               isinstance(r.get("answer"), str) and r["answer"].strip())
        c.true(f"[實錄 {path.stem}] 抽得出引用", r.get("citations"))
        c.true(f"[實錄 {path.stem}] 引用都是網址",
               all(u.startswith(("http://", "https://")) for u in r.get("citations", [])))
    return found


def run_cli(script: Path, args: list[str], cwd: Path) -> subprocess.CompletedProcess:
    # -I:不讀環境變數、不把腳本所在目錄以外的路徑加進 sys.path。
    # 腳本單獨放在空目錄裡跑,證明它不依賴同套件的其他檔案——Agensi 正是這樣執行的。
    return subprocess.run([sys.executable, "-I", str(script), *args],
                          capture_output=True, text=True, cwd=cwd, timeout=60)


def check_cli(c: Checker) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        script = tmp / "compute_sov.py"
        shutil.copy(TARGET, script)

        lines = [
            {"query": "q1", "engine": "chatgpt", "tool": "cloro", "response": CLORO_LIKE},
            {"query": "q1", "engine": "chatgpt", "tool": "cloro",
             "response": {"text": "Nothing relevant.", "citationPills": []}},
            {"query": "q1", "engine": "perplexity", "tool": "anyapi", "response": PPLX_LIKE},
        ]
        resp = tmp / "responses.jsonl"
        resp.write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")
        out = tmp / "result.json"

        p = run_cli(script, ["score", str(resp), "--brand-domain", "https://www.example.com/",
                             "--brand-names", "Example Books", "-o", str(out)], tmp)
        c.eq("score 成功結束", p.returncode, 0)
        if p.returncode == 0:
            d = json.loads(out.read_text(encoding="utf-8"))
            c.eq("輸出沿用可見度量測的 tool 名稱", d.get("tool"), "aeo-visibility-check")
            c.eq("輸出標明是代理量測", d.get("measurement_type"), "proxy")
            c.true("輸出附上代理量測註記", d.get("measurement_caveat"))
            c.eq("品牌網域已正規化", d.get("brand_domain"), "example.com")
            c.eq("保留使用者原始輸入", d.get("brand_domain_input"), "https://www.example.com/")
            c.eq("只給一個網域時也列在 brand_domains", d.get("brand_domains"), ["example.com"])
            c.eq("記錄每個引擎用了哪個工具", d.get("engines_used"),
                 {"chatgpt": "cloro", "perplexity": "anyapi"})
            c.eq("記錄每題每引擎的最大採樣數", d.get("samples_per_query_per_engine"), 2)
            c.eq("CLI 算出的引用率", d["results"][0]["engines"]["chatgpt"]["summary"]["citation_rate"],
                 0.5)
        else:
            print(p.stderr)

        p = run_cli(script, ["estimate", "--queries", "20", "--samples", "3",
                             "--price", "chatgpt=0.0037", "--price", "perplexity=0.0026"], tmp)
        c.eq("estimate 成功結束", p.returncode, 0)
        if p.returncode == 0:
            est = json.loads(p.stdout)
            c.eq("estimate 總呼叫次數", est.get("total_calls"), 120)
            c.eq("estimate 金額", est.get("estimated_usd"), 0.378)

        bad = tmp / "bad.jsonl"
        bad.write_text(json.dumps(lines[0]) + "\n{not json\n", encoding="utf-8")
        p = run_cli(script, ["score", str(bad), "--brand-domain", "example.com"], tmp)
        c.eq("JSONL 有壞行時以退出碼 2 結束", p.returncode, 2)
        c.true("錯誤訊息指出第幾行", "line 2" in p.stderr)

        missing = tmp / "missing.jsonl"
        missing.write_text(json.dumps({"query": "q1", "response": PPLX_LIKE}) + "\n",
                           encoding="utf-8")
        p = run_cli(script, ["score", str(missing), "--brand-domain", "example.com"], tmp)
        c.eq("缺 engine 欄位時以退出碼 2 結束", p.returncode, 2)
        c.true("缺欄位的錯誤訊息指出欄位名", "engine" in p.stderr)

        p = run_cli(script, ["estimate", "--queries", "5", "--samples", "3",
                             "--price", "chatgpt=abc"], tmp)
        c.eq("價格格式錯誤時拒絕執行", p.returncode, 2)


def check_brand_domain_matching(c: Checker, m) -> None:
    """品牌有好幾個網域時(例如另有地區網域),引用任何一個都算品牌被引用。

    example.com.tw 不是 example.com 的子網域,只給一個網域會把它漏掉。
    """
    s = m.score_answer("Plain text.", ["https://notexample.com.tw/a"],
                       ["example.com", "example.com.tw"], [])
    c.false("第二個品牌網域也逐段比對,前綴相似的網域不算", s["brand_cited"])


def check_brand_domains_cli(c: Checker) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        script = tmp / "compute_sov.py"
        shutil.copy(TARGET, script)
        resp = tmp / "responses.jsonl"
        resp.write_text(json.dumps({
            "query": "q1", "engine": "perplexity", "tool": "anyapi",
            "response": {"answer": "See the regional site.",
                         "citations": ["https://shop.example.com.tw/plans"]}}) + "\n",
            encoding="utf-8")
        out = tmp / "result.json"

        p = run_cli(script, ["score", str(resp), "--brand-domain",
                             "https://www.example.com/, example.com.tw,,www.example.com",
                             "-o", str(out)], tmp)
        c.eq("給多個品牌網域時 score 成功結束", p.returncode, 0)
        if p.returncode == 0:
            d = json.loads(out.read_text(encoding="utf-8"))
            c.eq("每個品牌網域都正規化,略過空項目與重複", d.get("brand_domains"),
                 ["example.com", "example.com.tw"])
            c.eq("brand_domain 沿用第一個網域", d.get("brand_domain"), "example.com")
            c.eq("引用第二個品牌網域的子網域也算品牌被引用",
                 d["results"][0]["engines"]["perplexity"]["summary"]["citation_rate"], 1.0)
        else:
            print(p.stderr)

        p = run_cli(script, ["score", str(resp), "--brand-domain", "example.com,https://",
                             "-o", str(out)], tmp)
        c.eq("有一個品牌網域讀不出來時以退出碼 2 結束", p.returncode, 2)
        c.true("錯誤訊息指出讀不出來的那一項", "'https://'" in p.stderr)


# 依 2026-12-09 實跑的 AnyAPI Perplexity 答案格式合成:本文用 ([網域][n]) 標來源,
# 用到的來源寫在本文後面的參考行;citations 是搜尋結果,比答案用到的多。
PPLX_REF_ANSWER = (
    "Acme Ledger is popular with freelancers ([acme.io][1]). "
    "Example Books has a free plan ([example.com][2]).\n\n"
    "[1]: https://acme.io/pricing \"Acme Ledger pricing\"\n"
    "[2]: https://www.example.com/plans \"Example Books plans\"\n")
PPLX_REF_CITATIONS = ["https://acme.io/pricing", "https://www.example.com/plans",
                      "https://news.site/review"]
# 品牌頁面只在搜尋結果裡,答案本文沒有用到。
PPLX_UNUSED_ANSWER = "Acme Ledger is popular ([acme.io][1]).\n\n[1]: https://acme.io/pricing \"Acme\"\n"


def check_text_links(c: Checker, m) -> None:
    """答案本文自己寫出的連結,和工具給的來源清單分開算。

    AnyAPI 的 Perplexity 工具,citations 是搜尋結果,答案只用到其中幾個,
    把用到的寫在本文後面。只看 citations,答案沒用到的品牌頁面也會算成引用。
    """
    s = m.score_answer(PPLX_REF_ANSWER, PPLX_REF_CITATIONS, "example.com", ["Example Books"])
    c.eq("參考行列出的網域依出現順序記下,www 去掉", s["text_link_domains"],
         ["acme.io", "example.com"])
    c.true("本文連到品牌網域", s["brand_linked_in_text"])

    s = m.score_answer(PPLX_UNUSED_ANSWER, PPLX_REF_CITATIONS, "example.com", [])
    c.true("品牌頁面在搜尋結果裡,照樣算引用", s["brand_cited"])
    c.false("本文沒連到品牌,不算本文連結", s["brand_linked_in_text"])

    s = m.score_answer("See [Acme pricing](https://acme.io/pricing) or https://shop.example.com。"
                       "另見 https://acme.io/blog.", [], "example.com", [])
    c.eq("行內連結和裸網址都算,緊接的標點不算進網域,同一網域只記一次",
         s["text_link_domains"], ["acme.io", "shop.example.com"])
    c.true("本文連到品牌的子網域也算", s["brand_linked_in_text"])

    s = m.score_answer("Try https://myexample.com/ today.", [], "example.com", [])
    c.false("前綴相似的網域不算本文連到品牌", s["brand_linked_in_text"])

    records = [
        {"query": "q1", "engine": "perplexity", "tool": "anyapi",
         "response": {"answer": PPLX_REF_ANSWER, "citations": PPLX_REF_CITATIONS}},
        {"query": "q1", "engine": "perplexity", "tool": "anyapi",
         "response": {"answer": PPLX_UNUSED_ANSWER, "citations": PPLX_REF_CITATIONS}},
        {"query": "q1", "engine": "perplexity", "tool": "anyapi",
         "response": {"answer": "I could not find a clear answer.",
                      "citations": ["https://www.example.com/plans"]}},
        {"query": "q1", "engine": "chatgpt", "tool": "cloro", "response": CLORO_LIKE},
    ]
    results = m.score_records(records, "example.com", ["Example Books"])
    s = results[0]["engines"]["perplexity"]["summary"]
    c.eq("引用率照舊看工具的來源清單,3/3", s["citation_rate"], 1.0)
    c.eq("本文連結率 1/3,本文沒有連結的答案也算在分母", s["text_link_rate"], 0.333)
    c.eq("本文連結的網域排名", s["text_link_share_of_voice"],
         [["acme.io", 2], ["example.com", 1]])
    s = results[0]["engines"]["chatgpt"]["summary"]
    c.eq("答案本文都沒有連結時,本文連結率記成 None,不記成 0", s["text_link_rate"], None)
    c.eq("答案本文都沒有連結時,本文連結排名是空的", s["text_link_share_of_voice"], [])


def check_text_links_cli(c: Checker) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        script = tmp / "compute_sov.py"
        shutil.copy(TARGET, script)
        lines = [
            {"query": "q1", "engine": "perplexity", "tool": "anyapi",
             "response": {"answer": PPLX_REF_ANSWER, "citations": PPLX_REF_CITATIONS}},
            {"query": "q2", "engine": "perplexity", "tool": "anyapi",
             "response": {"answer": PPLX_UNUSED_ANSWER, "citations": PPLX_REF_CITATIONS}},
        ]
        resp = tmp / "responses.jsonl"
        resp.write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")
        out = tmp / "result.json"

        p = run_cli(script, ["score", str(resp), "--brand-domain", "example.com",
                             "--brand-names", "Example Books", "-o", str(out)], tmp)
        c.eq("算本文連結時 score 成功結束", p.returncode, 0)
        if p.returncode == 0:
            d = json.loads(out.read_text(encoding="utf-8"))
            c.eq("整體本文連結排名跨題目累計", d.get("overall_text_link_share_of_voice"),
                 [["acme.io", 2], ["example.com", 1]])
            c.eq("整體引用排名照舊看工具的來源清單", d.get("overall_share_of_voice"),
                 [["acme.io", 2], ["example.com", 2], ["news.site", 2]])
        else:
            print(p.stderr)


def check_counts(c: Checker, m) -> None:
    """報告寫「3 次有 2 次」,次數由腳本給。

    只給比率時,agent 會把 0.667 照抄進報告,或自己從比率反推次數,
    這正是「每個數字都由腳本算」要避免的。分母一律是 usable_samples。
    """
    def sample(cited, mentioned, linked=False, text_links=()):
        return {"brand_cited": cited, "brand_mentioned": mentioned,
                "brand_linked_in_text": linked, "cited_domains": [],
                "text_link_domains": list(text_links)}

    s = m.summarize([sample(True, True), sample(True, False), sample(False, False),
                     {"error": "found: false, reason: not_found"}])
    c.eq("被引用的樣本數", s.get("cited_samples"), 2)
    c.eq("被提及的樣本數", s.get("mentioned_samples"), 1)
    c.eq("失敗樣本不算進次數的分母", s.get("usable_samples"), 3)
    c.eq("沒有一筆答案本文帶連結時,本文連結次數和 text_link_rate 一樣是 None",
         s.get("text_linked_samples"), None)

    s = m.summarize([
        sample(True, True, linked=True, text_links=["example.com"]),
        sample(True, True, linked=False, text_links=["acme.io"]),
        sample(False, True),  # 本文沒有連結的答案照樣算在分母
    ])
    c.eq("本文連到品牌的樣本數", s.get("text_linked_samples"), 1)
    c.eq("本文連結次數和比率對得上", s.get("text_link_rate"), round(1 / 3, 3))


def check_counts_cli(c: Checker) -> None:
    """命令列每題每引擎印一行,寫成「cited 1/3」,不再只印比率。"""
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        script = tmp / "compute_sov.py"
        shutil.copy(TARGET, script)
        cited = {"answer": "Example Books is a good pick.",
                 "citations": ["https://www.example.com/pricing"]}
        named = {"answer": "Example Books is fine.", "citations": ["https://acme.io/x"]}
        neither = {"answer": "Try Acme Ledger.", "citations": ["https://acme.io/x"]}
        lines = [
            {"query": "q1", "engine": "chatgpt", "tool": "cloro", "response": cited},
            {"query": "q1", "engine": "chatgpt", "tool": "cloro", "response": named},
            {"query": "q1", "engine": "chatgpt", "tool": "cloro", "response": neither},
            {"query": "q1", "engine": "perplexity", "tool": "anyapi",
             "response": {"answer": PPLX_REF_ANSWER, "citations": PPLX_REF_CITATIONS}},
            {"query": "q1", "engine": "perplexity", "tool": "anyapi",
             "error": "found: false, reason: not_found"},
            {"query": "q2", "engine": "perplexity", "tool": "anyapi",
             "error": "found: false, reason: not_found"},
        ]
        resp = tmp / "responses.jsonl"
        resp.write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")
        out = tmp / "result.json"

        p = run_cli(script, ["score", str(resp), "--brand-domain", "example.com",
                             "--brand-names", "Example Books", "-o", str(out)], tmp)
        c.eq("算次數時 score 成功結束", p.returncode, 0)
        if p.returncode != 0:
            print(p.stderr)
            return
        d = json.loads(out.read_text(encoding="utf-8"))
        summary = d["results"][0]["engines"]["chatgpt"]["summary"]
        c.eq("sov.json 記下被引用次數", summary.get("cited_samples"), 1)
        c.eq("sov.json 記下被提及次數", summary.get("mentioned_samples"), 2)

        rows = p.stderr.splitlines()
        chat = next((r for r in rows if r.startswith("chatgpt")), "")
        c.true("印出被引用的 k/n", "cited 1/3" in chat)
        c.true("印出被提及的 k/n", "mentioned 2/3" in chat)
        c.false("ChatGPT 的答案本文沒有連結,那行不印本文連結", "text links" in chat)
        pplx = next((r for r in rows if r.startswith("perplexity") and r.endswith("q1")), "")
        c.true("Perplexity 那行印出本文連結的 k/n", "text links 1/1" in pplx)
        c.true("有失敗樣本時,分母是可用樣本數", "cited 1/1" in pplx and "usable 1/2" in pplx)
        failed = next((r for r in rows if r.startswith("perplexity") and r.endswith("q2")), "")
        c.true("全部失敗的那行次數印成 -", "cited -" in failed and "usable 0/1" in failed)


def check_link_hosts(c: Checker, m) -> None:
    """網址的主機名照網址的規則讀,答案本文和來源清單用同一套。

    @ 前面是帳號,不是主機:https://example.com@other.example.net/ 連到的是
    other.example.net,照字面切會算成連到品牌。夾在另一個網址裡的網址(網頁封存、轉址)
    是那個網址的一部分,不是另一個連結。
    """
    s = m.score_answer("Plans: https://example.com@other.example.net/plans", [],
                       "example.com", [])
    c.eq("本文連結:主機是 @ 後面那段", s["text_link_domains"], ["other.example.net"])
    c.false("本文連結:@ 前面寫品牌網域,不算連到品牌", s["brand_linked_in_text"])

    s = m.score_answer("Archived: https://web.archive.org/web/2024/https://www.example.com/plans",
                       [], "example.com", [])
    c.eq("本文連結:夾在另一個網址裡的網址不另算", s["text_link_domains"], ["web.archive.org"])
    c.false("本文連結:封存網址裡夾著品牌網址,不算連到品牌", s["brand_linked_in_text"])

    s = m.score_answer("Not a link: xhttps://example.com/", [], "example.com", [])
    c.eq("本文連結:https:// 前面黏著英數字時不是網址", s["text_link_domains"], [])

    # 中文常直接接著網址寫;主機名裡的 i、k、s 也要讀完整
    # (re.IGNORECASE 配上排除非 ASCII 的字元類別,會連這三個字母一起排除)。
    s = m.score_answer("參考https://kiosk.example.com:8443/docs。另見 HTTPS://WWW.Example.COM/plans",
                       [], "example.com", [])
    c.eq("本文連結:中文緊接在前也算,連接埠去掉,大寫照讀,主機名不被截斷",
         s["text_link_domains"], ["kiosk.example.com", "example.com"])

    s = m.score_answer("Visit https://www.example.com. Or https://acme.io, today.", [],
                       "example.com", [])
    c.eq("本文連結:網址後面緊接的英文句點、逗號不算進主機名", s["text_link_domains"],
         ["example.com", "acme.io"])
    c.true("本文連結:句尾的品牌網址照算", s["brand_linked_in_text"])

    # 主機名整段都要合法。只取開頭合法的那段的話,主機名不合法的網址會被算成連到品牌。
    for bad in ("https://example.com,other.example.net/",
                "https://example.com%2e.other.example.net/",
                "https://example.com*.other.example.net/"):
        s = m.score_answer(f"See {bad} now.", [], "example.com", [])
        c.eq(f"本文連結:主機名不合法時整個網址不算({bad})", s["text_link_domains"], [])

    s = m.score_answer("Visit **https://www.example.com**. Or [https://acme.io] or "
                       "https://news.site./plans\n|https://shop.example.com|", [],
                       "example.com", [])
    c.eq("本文連結:Markdown 粗體、方括號、表格直線、主機名結尾的點都不影響主機名",
         s["text_link_domains"], ["example.com", "acme.io", "news.site", "shop.example.com"])

    # 反斜線:http(s) 網址裡瀏覽器把它當成斜線,主機到反斜線前面就結束了。
    s = m.score_answer("See https://other.example.net\\@example.com/plans now.",
                       ["https://other.example.net\\@example.com/"], "example.com", [])
    c.eq("本文連結:主機到反斜線前面為止", s["text_link_domains"], ["other.example.net"])
    c.eq("來源清單:主機到反斜線前面為止", s["cited_domains"], ["other.example.net"])
    c.false("反斜線後面寫品牌網域,不算本文連到品牌", s["brand_linked_in_text"])
    c.false("反斜線後面寫品牌網域,不算品牌被引用", s["brand_cited"])

    # 網址讀到引號、全形標點、中文字就斷開,瀏覽器卻會一路讀到下一個空白、斜線、? 或 #。
    # 後面那段有 @,或有句點接著另一段網域名稱,連結其實連到別的主機,整個網址不算。
    for text in ('See https://example.com"@other.example.net/ now.',
                 "見https://example.com：x@other.example.net/",
                 "見 https://example.com。other.example.net/",
                 "見 https://example.com．other.example.net/",
                 "See https://example.com's.other.example.net/ now.",
                 "見 https://example.comé.other.example.net/",
                 'See https://example.com"@2130706433/ now.'):  # 沒有句點的主機(127.0.0.1)
        s = m.score_answer(text, [], "example.com", [])
        c.eq(f"本文連結:瀏覽器會讀成別的主機時不算({text})", s["text_link_domains"], [])

    # 主機名直接黏著文字時,那些字可能是國際化網域名稱的一部分,分不出主機在哪裡結束,不算。
    # 主機名後面有路徑時,主機在斜線就結束了,後面黏著什麼都照算。
    s = m.score_answer("請見https://www.example.com了解詳情,或https://acme.io/docs了解詳情",
                       [], "example.com", [])
    c.eq("本文連結:主機名後面直接黏著文字時不算,有路徑時照算", s["text_link_domains"],
         ["acme.io"])

    # 中文標點、英文所有格接在主機名後面是常見寫法,不能因為上面的規則被漏算。
    s = m.score_answer("官網 https://www.example.com。另見（https://acme.io）、"
                       "「https://news.site」，或 https://shop.example.com，歡迎。\n"
                       "See https://blog.example.org's posts.", [], "example.com", [])
    c.eq("本文連結:主機名後面接中文標點、所有格照算", s["text_link_domains"],
         ["example.com", "acme.io", "news.site", "shop.example.com", "blog.example.org"])

    s = m.score_answer("x", ["https://example.com@other.example.net/",
                             "https://name@news.site:8443/a"], "example.com", [])
    c.eq("來源清單:帳號和連接埠都去掉,只留主機", s["cited_domains"],
         ["other.example.net", "news.site"])
    c.false("來源清單:@ 前面寫品牌網域,不算品牌被引用", s["brand_cited"])

    s = m.score_answer("x", ["https://www.example.com./plans"], "example.com", [])
    c.eq("來源清單:主機名結尾的點去掉(example.com. 和 example.com 是同一個主機)",
         s["cited_domains"], ["example.com"])
    c.true("來源清單:主機名結尾有點也算品牌被引用", s["brand_cited"])


def check_source_categories(c: Checker, m) -> None:
    """引用來源的類別:論壇、影音、地圖、新聞……報告要講「AI 引用的是哪一類來源」。

    分類只在 compute_sov.py 做,報告上的每個類別次數都能指回同一張表。
    """
    c.eq("ptt.cc 是論壇", m.classify_domain("ptt.cc", []), "forum")
    c.eq("子網域照母網域分類:tw.news.yahoo.com 是新聞", m.classify_domain("tw.news.yahoo.com", []),
         "news")
    c.eq("udn 部落格是部落格,不跟著 udn.com 算新聞", m.classify_domain("blog.udn.com", []), "blog")
    c.eq("udn 的新聞照樣是新聞", m.classify_domain("udn.com", []), "news")
    c.eq("google.com 搜尋和地圖分不開,不分類", m.classify_domain("google.com", []), "unclassified")
    c.eq("maps.google.com 是地圖", m.classify_domain("maps.google.com", []), "maps")
    c.eq("品牌網域優先:品牌架在痞客邦子網域上,算品牌不算部落格",
         m.classify_domain("mybrand.pixnet.net", ["mybrand.pixnet.net"]), "brand")
    c.eq("空字串不報錯,算未分類", m.classify_domain("", ["example.com"]), "unclassified")

    seen: dict[str, str] = {}
    dupes = []
    for cat, domains in m.SOURCE_CATEGORY_DOMAINS.items():
        for d in domains:
            if d in seen:
                dupes.append(f"{d}: {seen[d]} / {cat}")
            seen[d] = cat
    c.eq("分類表裡每個網域只屬於一個類別", dupes, [])
    c.eq("分類表的類別都有標籤,且不含 brand 與 unclassified",
         sorted(set(m.SOURCE_CATEGORY_DOMAINS) - (set(m.SOURCE_CATEGORY_LABELS)
                                                  - {"brand", "unclassified"})), [])

    s = m.score_answer("x", ["https://www.ptt.cc/bbs/a", "https://www.dcard.tw/f/x",
                             "https://example.com/"], "example.com", [])
    c.eq("樣本的類別不重複,依標籤順序", s["cited_source_categories"], ["brand", "forum"])

    s = m.score_answer("x", ["https://vertexaisearch.cloud.google.com/a",
                             "https://vertexaisearch.cloud.google.com/b"],
                       "example.com", [], citation_domains=["Some Title", "youtube.com"])
    c.eq("引擎給的網域讀不出來(Gemini 退回 title)時算未分類,不報錯",
         s["cited_source_categories"], ["video", "unclassified"])

    def sample(urls):
        return m.score_answer("x", urls, "example.com", [])

    old = {"brand_cited": False, "brand_mentioned": False, "brand_linked_in_text": False,
           "cited_domains": ["ptt.cc"], "text_link_domains": []}
    summary = m.summarize([sample(["https://www.ptt.cc/a"]),
                           sample(["https://www.dcard.tw/f/x", "https://www.ptt.cc/b"]),
                           old, {"error": "boom", "cited_domains": ["ptt.cc"],
                                 "cited_source_categories": ["forum"]}])
    cats = summary["source_category_samples"]
    c.eq("類別次數:兩筆引用論壇", cats.get("forum"), 2)
    c.eq("沒出現的類別記 0,不省略", cats.get("video"), 0)
    c.eq("每個類別都列出", list(cats), list(m.SOURCE_CATEGORY_LABELS))
    c.eq("舊樣本沒有類別欄位照樣算在分母,失敗樣本不算", summary["usable_samples"], 3)

    results = [{"query": "q1", "engines": {"perplexity": {"samples": [
        sample(["https://www.ptt.cc/a", "https://unknown.example.org/x"]),
        sample(["https://example.com/", "https://unknown.example.org/y", "https://other.tw/"]),
        # Gemini 的網域讀不出來時退回 title,那不是網域,補不進分類表。
        m.score_answer("x", ["https://vertexaisearch.cloud.google.com/a",
                             "https://vertexaisearch.cloud.google.com/b"], "example.com", [],
                       citation_domains=["some title", "unknown.example.org"]),
        # 失敗樣本就算帶著網域和類別,也不進任何計數。
        {"error": "boom", "cited_domains": ["ptt.cc", "error-only.example.net"],
         "cited_source_categories": ["forum", "unclassified"]},
    ]}}}]
    for r in results:
        for cell in r["engines"].values():
            cell["summary"] = m.summarize(cell["samples"])
    doc = m.build_document(results=results, brand_domain="example.com",
                           brand_domain_input="example.com", brand_names=[],
                           engines_used={"perplexity": "sonar"}, engines_skipped={},
                           samples_per_query_per_engine=3, cost_estimate=None, caveat="x")
    c.eq("整份文件附類別標籤", doc["source_category_labels"], m.SOURCE_CATEGORY_LABELS)
    c.eq("整體類別的分母是所有可用樣本", doc["overall_source_categories"]["usable_samples"], 3)
    c.eq("整體類別次數,失敗樣本帶的類別不算", doc["overall_source_categories"]["samples"]["forum"], 1)
    c.eq("整體品牌次數", doc["overall_source_categories"]["samples"]["brand"], 1)
    c.eq("未分類網域依樣本數排序;不含品牌、已分類網域、不是網域的字串、失敗樣本的網域",
         doc["overall_unclassified_domains"], [["unknown.example.org", 3], ["other.tw", 1]])


def main() -> int:
    m = load()
    c = Checker()
    check_source_categories(c, m)
    check_parse(c, m)
    check_scoring(c, m)
    check_mentions(c, m)
    check_not_found(c, m)
    check_batch(c, m)
    check_cli(c)
    check_brand_domain_matching(c, m)
    check_brand_domains_cli(c)
    check_text_links(c, m)
    check_text_links_cli(c)
    check_counts(c, m)
    check_counts_cli(c)
    check_link_hosts(c, m)
    n = check_recorded(c, m)
    if n:
        print(f"含 {n} 個真實錄製的工具輸出")
    else:
        print("沒有平台工具的真實錄製輸出(tests/fixtures/agensi/ 裡沒有 .json 檔)。"
              "錄製檔不進版控,只在錄製的電腦上有。"
              "以上只驗證了依工具說明合成的格式,驗不到說明與實際輸出的落差。")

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
