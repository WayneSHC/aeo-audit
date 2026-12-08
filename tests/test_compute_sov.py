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


def main() -> int:
    m = load()
    c = Checker()
    check_parse(c, m)
    check_scoring(c, m)
    check_mentions(c, m)
    check_not_found(c, m)
    check_cli(c)
    n = check_recorded(c, m)
    if n:
        print(f"含 {n} 個真實錄製的工具輸出")
    else:
        print("尚未錄製平台工具的真實輸出(tests/fixtures/agensi/ 是空的)。"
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
