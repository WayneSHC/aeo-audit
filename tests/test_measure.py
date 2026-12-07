#!/usr/bin/env python3
"""aeo-visibility-check 的離線測試。

這支腳本的網路層(三個引擎轉接函式)沒辦法在 CI 裡驗證,那需要真的 API key
而且每跑一次都要花錢。但**統計層可以**,而統計層才是報告上那些數字的來源:
引用率、提及率、變異數、Share of Voice。這些全是純函式,不碰網路。

刻意不用 pytest。這個專案的測試要能在只有 stdlib 的環境跑起來,
CI 不必為了跑測試先裝一套框架。
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TARGET = ROOT / "skills" / "aeo-visibility-check" / "scripts" / "measure.py"


def load_measure():
    """直接以檔案路徑載入。

    measure.py 的 shebang 是 `uv run --script`,而且頂層 import httpx。
    這裡只測純函式,所以先塞一個假的 httpx 進 sys.modules,
    避免為了跑測試而要求 CI 安裝一個根本不會被呼叫到的套件。
    """
    if "httpx" not in sys.modules:
        import types
        sys.modules["httpx"] = types.ModuleType("httpx")
    spec = importlib.util.spec_from_file_location("measure", TARGET)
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


def sample(cited: bool, mentioned: bool, domains: list[str]) -> dict:
    return {"brand_cited": cited, "brand_mentioned": mentioned, "cited_domains": domains}


def main() -> int:
    m = load_measure()
    c = Checker()

    # ---- 網域正規化 ----------------------------------------------------
    c.eq("裸網域原樣通過", m.normalize_brand_domain("example.com"), "example.com")
    c.eq("去掉 www", m.normalize_brand_domain("www.example.com"), "example.com")
    c.eq("完整網址取主機名", m.normalize_brand_domain("https://www.example.com/a/b?q=1"),
         "example.com")
    c.eq("大小寫收斂", m.normalize_brand_domain("  HTTPS://Example.COM/  "), "example.com")
    c.eq("帶埠號去掉埠", m.normalize_brand_domain("example.com:8443"), "example.com")

    # ---- 網域比對:這裡是引用率會不會灌水的關鍵 -------------------------
    c.true("完全相同視為命中", m.domain_matches("example.com", "example.com"))
    c.true("子網域視為命中", m.domain_matches("shop.example.com", "example.com"))
    c.false("前綴相似不算命中", m.domain_matches("myexample.com", "example.com"))
    c.false("後綴偽裝不算命中", m.domain_matches("example.com.attacker.net", "example.com"))
    c.false("反向包含不算命中", m.domain_matches("example.co", "example.com"))
    c.false("空字串不算命中", m.domain_matches("", "example.com"))

    # ---- summarize:報告數字的來源 --------------------------------------
    s = m.summarize([
        sample(True, True, ["example.com", "wiki.org"]),
        sample(False, True, ["wiki.org"]),
        sample(True, True, ["example.com"]),
        sample(False, False, []),
    ])
    c.eq("可用樣本數", s["usable_samples"], 4)
    c.eq("失敗樣本數", s["failed_samples"], 0)
    c.eq("引用率 2/4", s["citation_rate"], 0.5)
    c.eq("提及率 3/4", s["mention_rate"], 0.75)
    c.eq("引用變異數(母體標準差)", s["citation_stdev"], 0.5)
    # 同票數必須以網域名排序。原本用 Counter.most_common,同票時的順序取決於
    # set 走訪順序,而那受 PYTHONHASHSEED 影響——同一份資料跑兩次排名會不同。
    c.eq("Share of Voice 同票以網域名排序",
         s["share_of_voice"], [["example.com", 2], ["wiki.org", 2]])

    s_rank = m.summarize([
        sample(True, True, ["b.com", "a.com", "c.com"]),
        sample(True, True, ["c.com"]),
    ])
    c.eq("次數優先於字母序", s_rank["share_of_voice"],
         [["c.com", 2], ["a.com", 1], ["b.com", 1]])

    # 同一次回答重複引用同網域只能算一次,否則被引用多次的站會灌爆 SoV。
    s_dup = m.summarize([sample(True, True, ["example.com"] * 5)])
    c.eq("單次回答內重複網域只計一次", s_dup["share_of_voice"], [["example.com", 1]])

    # ---- 錯誤樣本必須被排除,不能拉低引用率 -----------------------------
    s_err = m.summarize([
        {"error": "HTTP 429: rate limited"},
        sample(True, True, ["example.com"]),
    ])
    c.eq("錯誤樣本不計入分母", s_err["usable_samples"], 1)
    c.eq("錯誤樣本另外記數", s_err["failed_samples"], 1)
    c.eq("引用率以可用樣本計算", s_err["citation_rate"], 1.0)

    s_all_err = m.summarize([{"error": "boom"}, {"error": "boom"}])
    c.eq("全部失敗時不產生引用率", s_all_err.get("citation_rate"), None)
    c.eq("全部失敗時可用樣本為 0", s_all_err["usable_samples"], 0)

    # 單一樣本的標準差沒有意義,必須是 0 而不是例外。
    c.eq("單樣本標準差為 0", m.summarize([sample(True, True, [])])["citation_stdev"], 0.0)

    # ---- 成本估算 -------------------------------------------------------
    est = m.estimate(["q1", "q2"], ["perplexity", "gemini"], 3)
    c.eq("總呼叫次數 = 題數 × 引擎數 × 採樣數", est["total_calls"], 12)
    c.eq("各引擎呼叫次數", est["calls_per_engine"], {"perplexity": 6, "gemini": 6})
    c.eq("預估金額", est["estimated_usd"], round(6 * 0.006 + 6 * 0.004, 2))

    # ---- 金鑰過濾 -------------------------------------------------------
    # 錯誤訊息會被寫進輸出 JSON,而那份 JSON 會被交給客戶、貼進 issue。
    # httpx 的 HTTPStatusError 訊息實測會夾帶完整 URL(含 query string),
    # 所以只要金鑰曾經出現在 URL 或標頭裡,就有機會流到那個檔案。
    #
    # 假金鑰一律用字串串接組出來,**不要寫成字面值**。validate_data.py 的金鑰外洩
    # 掃描是逐檔正規表示式比對,寫成字面值會讓這支測試檔自己被判成外洩金鑰而
    # 卡住 CI(這真的發生過)。串接後原始碼裡不存在符合金鑰形狀的字串,
    # 但執行期的值仍然完整,測到的東西不打折。
    fake_google = "AIza" + "Sy" + "B3xR7qP2mNvK8dL9wT4hJ6cF1gZ0aE5sQ"
    fake_openai = "sk-" + "proj-" + "abcdefghij0123456789XYZ"
    fake_pplx = "pplx-" + "abcdefghij0123456789XYZ"
    fake_bearer = "abcdefghij0123456789XYZ"

    leaky = ("HTTPStatusError: Client error '400' for url "
             f"'https://generativelanguage.googleapis.com/v1beta/x?key={fake_google}'")
    c.true("URL query 裡的金鑰被過濾", fake_google not in m.scrub(leaky))
    c.true("過濾後仍看得出是什麼錯", "HTTPStatusError" in m.scrub(leaky))
    c.true("OpenAI 金鑰被過濾", fake_openai not in m.scrub(f"Bad key: {fake_openai}"))
    c.true("Perplexity 金鑰被過濾", fake_pplx not in m.scrub(f"Bad key: {fake_pplx}"))
    c.true("Bearer 標頭裡的金鑰被過濾",
           fake_bearer not in m.scrub(
               "headers={'Authorization': 'Bearer " + fake_bearer + "'}"))
    c.eq("沒有金鑰時原樣通過", m.scrub("ReadTimeout: The read operation timed out"),
         "ReadTimeout: The read operation timed out")

    # ---- 方法論只能有一份實作 ------------------------------------------
    # 統計與網域比對放在 compute_sov.py,plugin 版(measure.py)與 Agensi 版共用。
    # measure.py 若又自己實作一份,兩個版本的數字遲早會分岔,而且沒有人會發現。
    for name in ("summarize", "rank_domains", "domain_matches",
                 "normalize_brand_domain", "score_answer"):
        c.eq(f"{name} 來自 compute_sov", getattr(getattr(m, name, None), "__module__", None),
             "compute_sov")

    # ---- 報告 -----------------------------------------------------------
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
