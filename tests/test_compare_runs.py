#!/usr/bin/env python3
"""compare_runs.py 的離線測試(僅用標準函式庫)。

兩輪重現性檢查是 90 天計畫第 1–2 週的驗收標準:同一家店、同一份題組連跑兩輪,
每個引擎的提及率與引用率差距要在事先登錄的範圍內(兩比例 z 檢定,門檻以
Bonferroni 校正,讓整體誤判率維持 5%)。
這裡驗的是判定邏輯本身,不打 API。
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "skills" / "aeo-visibility-check" / "scripts"
TARGET = SCRIPTS / "compare_runs.py"


def load():
    spec = importlib.util.spec_from_file_location("compare_runs", TARGET)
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


def sample(mentioned: bool = False, cited: bool = False) -> dict:
    return {"brand_mentioned": mentioned, "brand_cited": cited,
            "cited_domains": ["example.com"] if cited else ["other.tw"]}


def cell(mentioned: int, cited: int, n: int = 3, errors: int = 0, old: bool = False) -> dict:
    """n 筆可用樣本,前 mentioned 筆有提及、前 cited 筆有引用,另加 errors 筆失敗樣本。"""
    samples = [sample(i < mentioned, i < cited) for i in range(n)] + [{"error": "boom"}] * errors
    if old:
        # 舊版的摘要只有比率,沒有次數欄位。
        summary = {"usable_samples": n, "mention_rate": 0.0, "citation_rate": 0.0}
    else:
        summary = {"usable_samples": n, "mentioned_samples": mentioned, "cited_samples": cited}
    return {"samples": samples, "summary": summary}


LATER = "2026-12-14T03:00:00+00:00"   # 第二輪的預設時間:比第一輪晚一小時


def doc(cells: dict[str, list[dict]], queries: list[str] | None = None,
        measured_at: str = "2026-12-14T02:00:00+00:00", brands=("example.com",),
        n: int = 3, names=("好設計",)) -> dict:
    qs = queries or [f"q{i}" for i in range(len(next(iter(cells.values()))))]
    return {
        "measured_at": measured_at,
        "brand_domain": brands[0],
        "brand_domains": list(brands),
        "brand_names": list(names),
        "samples_per_query_per_engine": n,
        "results": [{"query": q, "engines": {e: cs[i] for e, cs in cells.items()}}
                    for i, q in enumerate(qs)],
    }


def check_totals(c: Checker, m) -> None:
    d = doc({"perplexity": [cell(1, 0), cell(2, 1)], "chatgpt": [cell(0, 0), cell(3, 3)]})
    c.eq("每個引擎把所有題目合併,引擎名排序", m.engine_totals(d), {
        "chatgpt": {"usable_samples": 6, "mentioned_samples": 3, "cited_samples": 3},
        "perplexity": {"usable_samples": 6, "mentioned_samples": 3, "cited_samples": 1},
    })
    d = doc({"gemini": [cell(0, 0, n=0, errors=3), cell(1, 1, errors=1)]})
    c.eq("全部失敗的格子算 0,失敗樣本不進分母", m.engine_totals(d),
         {"gemini": {"usable_samples": 3, "mentioned_samples": 1, "cited_samples": 1}})
    d = doc({"perplexity": [cell(2, 1, old=True)]})
    c.eq("舊版摘要沒有次數欄位時,從樣本重算", m.engine_totals(d),
         {"perplexity": {"usable_samples": 3, "mentioned_samples": 2, "cited_samples": 1}})
    d = doc({"perplexity": [cell(1, 0)]})
    d["results"][0]["engines"]["perplexity"]["summary"]["mentioned_samples"] = 99
    c.eq("不信任存檔裡的摘要,一律用 compute_sov.summarize 重算",
         m.engine_totals(d)["perplexity"]["mentioned_samples"], 1)


def check_z(c: Checker, m) -> None:
    c.eq("0/120 對 3/120:z 約 1.743", round(m.two_proportion_z(0, 120, 3, 120), 3), 1.743)
    c.eq("0/120 對 5/120:z 約 2.26", round(m.two_proportion_z(0, 120, 5, 120), 3), 2.26)
    c.eq("兩輪都是 0:z 為 0", m.two_proportion_z(0, 120, 0, 120), 0.0)
    c.eq("兩輪都是全部:z 為 0", m.two_proportion_z(120, 120, 120, 120), 0.0)
    c.eq("對稱:a、b 互換 z 不變", m.two_proportion_z(3, 120, 9, 110),
         m.two_proportion_z(9, 110, 3, 120))
    try:
        m.two_proportion_z(0, 0, 1, 10)
        c.eq("分母為 0 要報錯", "沒有報錯", "ValueError")
    except ValueError:
        c.eq("分母為 0 要報錯", "ValueError", "ValueError")
    c.eq("事先登錄:整體誤判率 5%、相隔 24 小時", (m.FAMILY_ALPHA, m.MAX_GAP_HOURS), (0.05, 24))
    # Bonferroni:k 個引擎、2k 項檢定,每項雙尾顯著水準 0.05/2k。
    c.eq("1 個引擎(2 項檢定)門檻", round(m.z_limit(2), 3), 2.241)
    c.eq("2 個引擎(4 項檢定)門檻", round(m.z_limit(4), 3), 2.498)
    c.eq("3 個引擎(6 項檢定)門檻", round(m.z_limit(6), 3), 2.638)
    # 判定用印出來的數字:z 與門檻都取到小數第三位再比,不會出現「z=2.638 超出範圍」
    # 卻寫著「門檻 z ≤ 2.638」。0/120 對 5/120 的 z 是 2.25973。
    ta = {"usable_samples": 120, "mentioned_samples": 0}
    tb = {"usable_samples": 120, "mentioned_samples": 5}
    tie = m._metric(ta, tb, "mentioned_samples", 2.25963)
    c.eq("z 與門檻印出來都是 2.26:判在範圍內", (tie["z"], tie["within"]), (2.26, True))
    c.false("z 2.260 對門檻 2.259:超出",
            m._metric(ta, tb, "mentioned_samples", 2.2594)["within"])


def check_compare(c: Checker, m) -> None:
    a = doc({"perplexity": [cell(1, 0), cell(2, 1)], "chatgpt": [cell(0, 0), cell(1, 0)]})
    b = doc({"perplexity": [cell(2, 0), cell(1, 1)], "chatgpt": [cell(1, 0), cell(0, 0)]},
            measured_at="2026-12-14T20:00:00+00:00")
    r = m.compare(a, b)
    c.true("同題組、同參數、間隔 18 小時:可比較", r["comparable"])
    c.eq("沒有不可比較的理由", r["reasons"], [])
    c.eq("間隔小時數", r["gap_hours"], 18.0)
    c.eq("兩輪的次數照實列出", r["engines"]["perplexity"]["mention"]["a"], [3, 6])
    c.eq("b 輪次數", r["engines"]["perplexity"]["mention"]["b"], [3, 6])
    c.eq("次數相同 z 為 0", r["engines"]["perplexity"]["mention"]["z"], 0.0)
    c.true("在範圍內", r["engines"]["perplexity"]["citation"]["within"])
    c.true("全部引擎都在範圍內:通過", r["reproducible"])
    c.eq("引擎依名稱排序", list(r["engines"]), ["chatgpt", "perplexity"])

    # 一輪 0/30、一輪 10/30:明顯超出。
    a = doc({"perplexity": [cell(0, 0, n=30)]}, n=30)
    b = doc({"perplexity": [cell(10, 0, n=30)]}, n=30)
    r = m.compare(a, b)
    c.false("提及率 0/30 對 10/30 超出範圍", r["engines"]["perplexity"]["mention"]["within"])
    c.true("引用率兩輪都 0 仍在範圍內", r["engines"]["perplexity"]["citation"]["within"])
    c.false("任一指標超出:不通過", r["reproducible"])

    # Bonferroni:0/120 對 5/120 的 z 約 2.26。只有 1 個引擎(門檻 2.241)時超出,
    # 多一個兩輪相同的引擎(4 項檢定,門檻 2.498)時在範圍內。
    one_a = doc({"perplexity": [cell(0, 0, n=120)]}, n=120)
    one_b = doc({"perplexity": [cell(5, 0, n=120)]}, n=120, measured_at=LATER)
    r = m.compare(one_a, one_b)
    c.eq("1 個引擎:門檻與檢定數", (r["z_limit"], r["tests"]), (2.241, 2))
    c.false("1 個引擎:z 2.26 超出 2.241", r["engines"]["perplexity"]["mention"]["within"])
    two_a = doc({"perplexity": [cell(0, 0, n=120)], "gemini": [cell(1, 0, n=120)]}, n=120)
    two_b = doc({"perplexity": [cell(5, 0, n=120)], "gemini": [cell(1, 0, n=120)]}, n=120,
                measured_at=LATER)
    r = m.compare(two_a, two_b)
    c.eq("2 個引擎:門檻與檢定數", (r["z_limit"], r["tests"]), (2.498, 4))
    c.true("2 個引擎:同樣 z 2.26 在範圍內", r["engines"]["perplexity"]["mention"]["within"])
    c.true("2 個引擎:全部在範圍內", r["reproducible"])

    def reasons(x, y):
        return m.compare(x, y)["reasons"]

    base = doc({"perplexity": [cell(1, 0)]}, queries=["甲"])

    def second(**kw):
        return doc({"perplexity": [cell(1, 0)]}, **{"queries": ["甲"], "measured_at": LATER, **kw})

    c.eq("同題組、同參數:可比較", reasons(base, second()), [])
    c.eq("題組不同:不可比較", reasons(base, second(queries=["乙"])), ["兩輪的題組不同"])
    c.eq("題目順序也要相同",
         reasons(doc({"perplexity": [cell(1, 0), cell(1, 0)]}, queries=["甲", "乙"]),
                 doc({"perplexity": [cell(1, 0), cell(1, 0)]}, queries=["乙", "甲"],
                     measured_at=LATER)),
         ["兩輪的題組不同"])
    c.eq("每格採樣次數不同:不可比較", reasons(base, second(n=5)),
         ["兩輪的每格採樣次數不同（3 對 5）"])
    c.eq("品牌網域不同:不可比較", reasons(base, second(brands=("other.tw",))),
         ["兩輪的品牌網域不同"])
    c.eq("品牌網域順序不同仍可比較",
         reasons(doc({"perplexity": [cell(1, 0)]}, queries=["甲"], brands=("a.tw", "b.tw")),
                 second(brands=("b.tw", "a.tw"))),
         [])
    c.eq("品牌名稱不同:不可比較(多了別名會讓提及率變高,不是雜訊)",
         reasons(base, second(names=("好設計", "Good Design"))), ["兩輪的品牌名稱不同"])
    c.eq("品牌名稱只差大小寫與順序仍可比較",
         reasons(doc({"perplexity": [cell(1, 0)]}, queries=["甲"], names=("Good", "好設計")),
                 second(names=("好設計", "good"))),
         [])
    c.eq("同一份結果自己比:不可比較", reasons(base, json.loads(json.dumps(base))),
         ["兩份是同一輪的結果"])
    late = doc({"perplexity": [cell(1, 0)]}, queries=["甲"],
               measured_at="2026-12-15T03:00:00+00:00")
    c.eq("間隔 25 小時:不可比較", reasons(base, late), ["兩輪相隔 25.0 小時，超過 24 小時"])
    c.eq("先後順序顛倒也一樣算間隔", m.compare(late, base)["gap_hours"], 25.0)
    edge = doc({"perplexity": [cell(1, 0)]}, queries=["甲"],
               measured_at="2026-12-15T02:00:00+00:00")
    c.eq("剛好 24 小時:可比較", (reasons(base, edge), m.compare(base, edge)["gap_hours"]),
         ([], 24.0))
    over = doc({"perplexity": [cell(1, 0)]}, queries=["甲"],
               measured_at="2026-12-15T02:00:30+00:00")
    c.eq("24 小時又 30 秒:先判定再進位,顯示 24.1 小時", reasons(base, over),
         ["兩輪相隔 24.1 小時，超過 24 小時"])
    missing = doc({"perplexity": [cell(1, 0)]}, queries=["甲"], measured_at="")
    c.eq("量測時間缺漏:不可比較", reasons(base, missing), ["量測時間缺漏或無法解讀"])
    r = m.compare(base, late)
    c.false("不可比較時不給通過", r["reproducible"])
    c.eq("不可比較時不做引擎判定", r["engines"], {})

    a = doc({"perplexity": [cell(1, 0)], "gemini": [cell(1, 0)]})
    b = doc({"perplexity": [cell(1, 0)], "chatgpt": [cell(1, 0)]})
    r = m.compare(a, b)
    c.eq("只在一輪出現的引擎另外列出", r["engines_only_in_one"], ["chatgpt", "gemini"])
    c.eq("只比兩輪都有的引擎", list(r["engines"]), ["perplexity"])
    c.true("共同引擎都在範圍內仍算通過", r["reproducible"])

    a = doc({"perplexity": [cell(0, 0, n=0, errors=3)]})
    b = doc({"perplexity": [cell(1, 0)]})
    r = m.compare(a, b)
    c.eq("一輪全部失敗:無法判定", r["engines"]["perplexity"]["mention"]["within"], None)
    c.eq("無法判定時 z 為 None", r["engines"]["perplexity"]["mention"]["z"], None)
    c.false("有無法判定的引擎:不通過", r["reproducible"])

    a = doc({"perplexity": [cell(1, 0)]})
    r = m.compare(a, doc({"chatgpt": [cell(1, 0)]}))
    c.true("沒有共同引擎仍可比較", r["comparable"])
    c.false("沒有共同引擎:不通過", r["reproducible"])


def check_validation(c: Checker, m) -> None:
    if not hasattr(m, "check_measurement"):
        c.eq("有 check_measurement()", False, True)
        return

    def rejects(label: str, d) -> None:
        try:
            m.check_measurement(d)
            c.eq(label, "沒有報錯", "ValueError")
        except ValueError:
            c.eq(label, "ValueError", "ValueError")

    m.check_measurement(doc({"perplexity": [cell(1, 0, errors=1)]}))
    m.check_measurement(doc({"perplexity": [cell(1, 0, old=True)]}))
    c.true("正常的量測結果與舊版格式都收", True)
    rejects("JSON 陣列不收", [doc({"perplexity": [cell(1, 0)]})])
    rejects("技術稽核的結果不收", {"tool": "aeo-technical-audit", "schema_version": 1,
                                   "url": "https://example.com/"})
    rejects("沒有 results 不收", {"measured_at": "2026-12-14T02:00:00+00:00"})
    rejects("results 是空的不收", {"results": []})
    rejects("engines 不是物件不收", {"results": [{"query": "甲", "engines": "perplexity"}]})
    rejects("樣本缺欄位不收",
            {"results": [{"query": "甲", "engines": {"perplexity": {"samples": [{"x": 1}]}}}]})


def run_cli(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(TARGET), *args], capture_output=True,
                          text=True, encoding="utf-8")


def check_cli(c: Checker) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)

        def write(name: str, d: dict) -> str:
            p = t / name
            p.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
            return str(p)

        a = write("a.json", doc({"perplexity": [cell(1, 0)]}, queries=["甲"]))
        b = write("b.json", doc({"perplexity": [cell(2, 0)]}, queries=["甲"]))
        far = write("far.json", doc({"perplexity": [cell(0, 0, n=30)]}, queries=["甲"], n=30))
        far2 = write("far2.json", doc({"perplexity": [cell(10, 0, n=30)]}, queries=["甲"], n=30))
        other = write("other.json", doc({"perplexity": [cell(1, 0)]}, queries=["乙"]))

        p = run_cli(a, b)
        c.eq("在範圍內:退出碼 0", p.returncode, 0)
        c.true("輸出寫明通過", "在範圍內" in p.stdout)
        c.true("輸出列出兩輪次數", "1/3" in p.stdout and "2/3" in p.stdout)
        p = run_cli(far, far2)
        c.eq("超出範圍:退出碼 1", p.returncode, 1)
        c.true("輸出寫明超出", "超出範圍" in p.stdout)
        p = run_cli(a, other)
        c.eq("不可比較:退出碼 2", p.returncode, 2)
        c.true("寫出不可比較的理由", "兩輪的題組不同" in p.stdout)
        p = run_cli(a)
        c.eq("少一個檔案:退出碼 2", p.returncode, 2)
        p = run_cli(a, str(t / "nope.json"))
        c.eq("檔案不存在:退出碼 2", p.returncode, 2)
        out = t / "result.json"
        p = run_cli(a, b, "--out", str(out))
        c.eq("--out 照樣回傳判定結果", p.returncode, 0)
        c.true("--out 寫出 JSON", out.exists() and json.loads(out.read_text("utf-8"))["reproducible"])
        p = run_cli(a, b, "--out", str(t / "no-such-dir" / "result.json"))
        c.eq("--out 的資料夾不存在:退出碼 2", p.returncode, 2)
        c.false("--out 的資料夾不存在:不噴 traceback", "Traceback" in p.stderr)
        listed = write("list.json", [doc({"perplexity": [cell(1, 0)]})])
        p = run_cli(listed, b)
        c.eq("內容是 JSON 陣列:退出碼 2", p.returncode, 2)
        c.false("內容是 JSON 陣列:不噴 traceback", "Traceback" in p.stderr)
        tech = write("tech.json", {"tool": "aeo-technical-audit", "schema_version": 1})
        p = run_cli(tech, b)
        c.eq("技術稽核的結果:退出碼 2", p.returncode, 2)
        c.true("技術稽核的結果:寫明原因", "aeo-technical-audit" in p.stderr)


def main() -> int:
    if not TARGET.exists():
        print(f"找不到 {TARGET.relative_to(ROOT)}")
        return 1
    m = load()
    c = Checker()
    check_totals(c, m)
    check_z(c, m)
    check_compare(c, m)
    check_validation(c, m)
    check_cli(c)
    for f in c.failed:
        print(f"  FAIL  {f}")
    print(f"通過 {c.passed} 項" + (f",失敗 {len(c.failed)} 項" if c.failed else ""))
    if c.failed:
        return 1
    print("全部通過")
    return 0


if __name__ == "__main__":
    sys.exit(main())
