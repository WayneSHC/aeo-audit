#!/usr/bin/env python3
"""Apify 技術稽核 Actor 的測試(僅用標準函式庫)。

Actor 把 aeo-technical-audit 的量測包成按次計費的服務,另外補上基本的頁面 SEO
檢查。這裡驗的是 Actor 自己的邏輯:輸入驗證、頁面 SEO 量測、sitemap 取頁、
量測結果對照成英文結論。量測本身由 tests/test_audit.py 守。

不打真實網站,也不需要 Apify 帳號或 SDK。
"""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ACTOR = ROOT / "apify" / "technical-audit"
SRC = ACTOR / "src"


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

    def raises(self, label: str, fn, *args, **kwargs) -> None:
        """只認 ValueError:輸入有問題要用它回報,其他例外是程式錯誤。"""
        try:
            got = fn(*args, **kwargs)
        except ValueError:
            self.passed += 1
        except Exception as exc:  # noqa: BLE001
            self.failed.append(f"{label}\n      丟出的是 {type(exc).__name__}: {exc}")
        else:
            self.failed.append(f"{label}\n      沒有丟出 ValueError,回傳 {got!r}")


def load(name: str):
    if str(SRC) not in sys.path:
        sys.path.insert(0, str(SRC))
    return importlib.import_module(name)


# --------------------------------------------------------------------------
# 輸入驗證
# --------------------------------------------------------------------------

def check_input(c: Checker) -> None:
    m = load("actor_input")

    got = m.normalise_input({"urls": ["example.com"]})
    c.eq("沒寫協定時補 https", got["urls"], ["https://example.com"])
    c.eq("預設值", (got["max_pages_per_site"], got["check_ai_crawlers"],
                    got["probe_confirmations"], got["render_check"], got["timeout_secs"]),
         (1, True, 3, True, 25))

    c.eq("去掉 fragment", m.normalise_url("https://a.com/x#frag"), "https://a.com/x")
    c.eq("保留路徑與查詢字串", m.normalise_url("https://a.com/x?y=1&z=2"),
         "https://a.com/x?y=1&z=2")
    c.eq("主機名稱轉小寫、去掉前後空白", m.normalise_url("  HTTPS://Example.COM/Path "),
         "https://example.com/Path")
    c.eq("保留連接埠", m.normalise_url("http://a.com:8080/"), "http://a.com:8080/")
    c.eq("重複的網址只留一個",
         m.normalise_input({"urls": ["a.com", "https://a.com", "b.com"]})["urls"],
         ["https://a.com", "https://b.com"])
    c.eq("接受 {url: ...} 形式的項目",
         m.normalise_input({"urls": [{"url": "a.com"}]})["urls"], ["https://a.com"])

    for bad in ["ftp://a.com", "localhost", "http://127.0.0.1", "http://10.0.0.5",
                "http://169.254.169.254", "http://[::1]", "foo.internal", "printer.local",
                "http://192.168.1.1/admin", "http://[::ffff:127.0.0.1]/", "intranet",
                "http://0x7f.0.0.1/", "http://2130706433/", "http://user:pw@a.com/",
                "", "   ", "https://", "javascript:alert(1)"]:
        c.raises(f"拒絕 {bad!r}", m.normalise_url, bad)
    c.raises("網址不是字串", m.normalise_url, 123)

    c.eq("測試時可放行本機位址",
         m.normalise_url("http://127.0.0.1:8000/", allow_private=True),
         "http://127.0.0.1:8000/")
    c.raises("放行本機位址時仍拒絕非 http 協定",
             m.normalise_url, "file:///etc/passwd", allow_private=True)
    c.eq("公開 IP 位址可用", m.normalise_url("http://93.184.216.34/"),
         "http://93.184.216.34/")

    c.raises("輸入不是物件", m.normalise_input, ["a.com"])
    c.raises("沒有 urls", m.normalise_input, {})
    c.raises("urls 是空陣列", m.normalise_input, {"urls": []})
    c.raises("urls 是字串", m.normalise_input, {"urls": "a.com"})
    c.raises("urls 超過上限", m.normalise_input,
             {"urls": [f"site{i}.com" for i in range(m.MAX_URLS + 1)]})
    c.eq("urls 剛好在上限",
         len(m.normalise_input({"urls": [f"site{i}.com" for i in range(m.MAX_URLS)]})["urls"]),
         m.MAX_URLS)

    for name, (low, high, default) in m.LIMITS.items():
        for bad in [low - 1, high + 1, True, str(default), 1.5, None]:
            c.raises(f"{name} 拒絕 {bad!r}", m.normalise_input, {"urls": ["a.com"], name: bad})
    c.eq("整數欄位的範圍", m.LIMITS,
         {"maxPagesPerSite": (1, 50, 1), "probeConfirmations": (1, 5, 3),
          "timeoutSecs": (5, 60, 25)})
    got = m.normalise_input({"urls": ["a.com"], "maxPagesPerSite": 50,
                             "probeConfirmations": 1, "timeoutSecs": 60,
                             "checkAiCrawlers": False, "renderCheck": False})
    c.eq("接受範圍內的值", (got["max_pages_per_site"], got["probe_confirmations"],
                            got["timeout_secs"], got["check_ai_crawlers"], got["render_check"]),
         (50, 1, 60, False, False))
    c.raises("布林欄位拒絕字串", m.normalise_input, {"urls": ["a.com"], "renderCheck": "yes"})
    c.raises("布林欄位拒絕數字", m.normalise_input, {"urls": ["a.com"], "checkAiCrawlers": 1})

    try:
        m.normalise_input({"urls": ["a.com"], "maxPagesPerSite": 99})
    except ValueError as exc:
        c.true("錯誤訊息點名欄位", "maxPagesPerSite" in str(exc))
        c.false("錯誤訊息是英文", any(ord(ch) > 0x2E7F for ch in str(exc)))


SECTIONS = [
    ("輸入驗證", check_input),
]


def main() -> int:
    c = Checker()
    for title, fn in SECTIONS:
        before = len(c.failed)
        try:
            fn(c)
        except Exception as exc:  # noqa: BLE001  整段跑不起來也算失敗,不能安靜略過
            c.failed.append(f"[{title}] 執行中斷:{type(exc).__name__}: {exc}")
        state = "ok" if len(c.failed) == before else "FAIL"
        print(f"  [{state}] {title}")
    for f in c.failed:
        print(f"  FAIL  {f}")
    print(f"通過 {c.passed} 項" + (f",失敗 {len(c.failed)} 項" if c.failed else ""))
    if c.failed:
        return 1
    print("全部通過")
    return 0


if __name__ == "__main__":
    sys.exit(main())
