#!/usr/bin/env python3
"""稽核腳本的迴歸測試(僅用標準函式庫)。

刻意不打真實網站。CI 每次跑都連外會有兩個問題:網路波動造成假失敗,
以及對方站點的內容改了就測不出東西。改用本地 fixture 伺服器之後,
斷言可以寫死成精確值,才真的是迴歸測試而不是冒煙測試。

fixture 伺服器會針對特定 User-Agent 回傳不同結果,用來驗證
「差別待遇」與「差別供稿」這兩種阻擋——那是只看 robots.txt 的工具抓不到的,
也是這個專案最主要的差異化,壞掉必須立刻知道。
"""

from __future__ import annotations

import json
import subprocess
import sys
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
FIXTURES = HERE / "fixtures"
SCRIPTS = HERE.parent / "skills" / "aeo-technical-audit" / "scripts"

TINY_PAGE = b"<!doctype html><html><body><p>Nothing here.</p></body></html>"


class FixtureHandler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=str(FIXTURES), **kw)

    def log_message(self, *a):  # 保持 CI 輸出乾淨
        pass

    def do_GET(self):
        ua = self.headers.get("User-Agent", "")

        # 差別待遇:瀏覽器拿 200,這個 bot 拿 404
        if "Perplexity-User" in ua:
            self.send_error(404)
            return

        # 差別供稿:狀態碼正常,但內容被抽掉大半
        if "DuckAssistBot" in ua:
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(TINY_PAGE)))
            self.end_headers()
            self.wfile.write(TINY_PAGE)
            return

        super().do_GET()


def start_server() -> tuple[ThreadingHTTPServer, str]:
    srv = ThreadingHTTPServer(("127.0.0.1", 0), FixtureHandler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


def run_audit(url: str, out: Path, extra: list[str]) -> dict:
    cmd = ["uv", "run", "--script", str(SCRIPTS / "audit.py"), url, "-o", str(out), *extra]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    if proc.returncode != 0:
        raise SystemExit(f"audit.py 失敗 (exit {proc.returncode})\n{proc.stderr[-2000:]}")
    return json.loads(out.read_text(encoding="utf-8"))


class Checks:
    def __init__(self):
        self.failures: list[str] = []
        self.passed = 0

    def eq(self, label: str, actual, expected):
        if actual == expected:
            self.passed += 1
            print(f"  PASS  {label}")
        else:
            self.failures.append(f"{label}: 預期 {expected!r},實得 {actual!r}")
            print(f"  FAIL  {label}: 預期 {expected!r},實得 {actual!r}")

    def true(self, label: str, actual, detail: str = ""):
        self.eq(label, bool(actual), True) if actual else self._fail(label, detail)

    def _fail(self, label, detail):
        self.failures.append(f"{label}{': ' + detail if detail else ''}")
        print(f"  FAIL  {label}{': ' + detail if detail else ''}")


def bot(data: dict, ua: str) -> dict:
    return next(b for b in data["bots"] if b["ua"] == ua)


def main() -> int:
    want_render = "--with-render" in sys.argv
    srv, base = start_server()
    tmp = HERE / ".ci-out"
    tmp.mkdir(exist_ok=True)
    c = Checks()

    try:
        print("\n[1] 靜態層稽核 (index.html)")
        d = run_audit(f"{base}/index.html", tmp / "static.json", ["--skip-render"])

        # --- 爬蟲:宣告層 ---
        c.eq("robots.txt 擋掉檢索型 PerplexityBot",
             bot(d, "PerplexityBot")["declared_allowed"], False)
        c.eq("robots.txt 擋掉訓練型 GPTBot",
             bot(d, "GPTBot")["declared_allowed"], False)
        c.eq("GPTBot 分類為 training(擋掉不影響可見度)",
             bot(d, "GPTBot")["purpose"], "training")
        c.eq("PerplexityBot 分類為 retrieval",
             bot(d, "PerplexityBot")["purpose"], "retrieval")
        c.eq("未被 robots.txt 提及的 OAI-SearchBot 應放行",
             bot(d, "OAI-SearchBot")["declared_allowed"], True)

        # --- 爬蟲:實測層(只看 robots.txt 的工具抓不到這兩項) ---
        pu = bot(d, "Perplexity-User")["live"]
        c.eq("偵測到差別待遇 (404 vs 200)", pu["blocked"], True)
        c.true("差別待遇的原因有寫明", "差別待遇" in pu["reason"], pu["reason"])

        da = bot(d, "DuckAssistBot")["live"]
        c.eq("偵測到差別供稿 (內容量過少)", da["blocked"], True)
        c.true("差別供稿的原因有寫明", "差別供稿" in da["reason"], da["reason"])

        c.eq("正常 bot 未被誤判為封鎖",
             bot(d, "OAI-SearchBot")["live"]["blocked"], False)

        # --- 結構化資料 ---
        sd = d["structured_data"]
        c.eq("辨識出 Organization", sd["has_organization"], True)
        c.eq("辨識出 Organization 的 @id", sd["organization_has_id"], True)
        c.eq("辨識出 FAQPage", sd["has_faqpage"], True)
        c.eq("sameAs 外部連結計數", sd["same_as_count"], 2)
        c.eq("抓到 1 個 JSON-LD 語法錯誤", len(sd["parse_errors"]), 1)
        c.eq("抓到 1 筆 FAQ 答案未出現在可見內容",
             len(sd["faq_answers_not_in_visible_text"]), 1)

        # --- 降級路徑 ---
        c.eq("--skip-render 時渲染比對標為未量測", d["render_gap"]["measured"], False)
        c.eq("無 CrUX key 時標為不可用", d["core_web_vitals"]["available"], False)

        print("\n[2] 報告產生器")
        rep = tmp / "static.html"
        subprocess.run([sys.executable, str(SCRIPTS / "build_report.py"),
                        str(tmp / "static.json"), str(rep)],
                       check=True, capture_output=True, timeout=120)
        html = rep.read_text(encoding="utf-8")
        c.true("報告產生成功且非空", len(html) > 3000, f"{len(html)} bytes")
        c.true("報告分開呈現檢索型與訓練型",
               "檢索型" in html and "訓練型" in html)
        c.true("報告未引入綜合評分", "不提供綜合分數" in html)
        c.true("報告支援深色模式", "prefers-color-scheme" in html)

        if want_render:
            print("\n[3] 渲染落差 (csr.html,需要 Chromium)")
            d2 = run_audit(f"{base}/csr.html", tmp / "csr.json", [])
            g = d2["render_gap"]
            c.eq("渲染比對有執行", g["measured"], True)
            c.true("偵測到 JS 注入的內容靜態抓不到",
                   g["sentences_missing_from_static"] >= 2,
                   f"missing={g['sentences_missing_from_static']}")
            c.true("句子涵蓋率低於 100%",
                   g["sentence_coverage"] is not None and g["sentence_coverage"] < 1.0,
                   f"coverage={g['sentence_coverage']}")
            c.true("缺失範例含實際句子", bool(g["missing_samples"]))
        else:
            print("\n[3] 渲染落差:略過(加 --with-render 啟用)")

    finally:
        srv.shutdown()

    print(f"\n{'='*56}")
    if c.failures:
        print(f"失敗 {len(c.failures)} 項 / 通過 {c.passed} 項\n")
        for f in c.failures:
            print(f"  - {f}")
        return 1
    print(f"全部通過({c.passed} 項)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
