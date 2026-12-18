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


# 機率性阻擋的模擬用計數器。真實世界裡 Cloudflare 這類 bot 管理不是
# 「這個 UA 一律擋」,而是同一個 UA 有時 403、有時 200(2026-08-24 對
# openai.com 實測:間隔發四次得到 403/200/200/403)。單次探測會把擲硬幣
# 的結果寫成事實,所以這裡要有一個會翻轉的 fixture 來守住複驗邏輯。
_flaky_hits: dict[str, int] = {}
_flaky_lock = threading.Lock()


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

        # 機率性阻擋:第一次擋,之後放行。複驗會拿到混合結果,
        # 正確行為是標為「間歇」,不是斷言封鎖也不是斷言放行。
        if "Amazonbot" in ua:
            with _flaky_lock:
                _flaky_hits["Amazonbot"] = n = _flaky_hits.get("Amazonbot", 0) + 1
            if n == 1:
                self.send_error(403)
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

        # --- 宣告層的例外:官方說可能不理會 robots.txt 的 bot ---
        # robots.txt 擋不住它們。照舊跳過實測的話,報告會寫成已封鎖,
        # CDN/WAF 那一層真正擋了沒有也看不到。
        cu = bot(d, "ChatGPT-User")
        c.eq("robots.txt 寫了封鎖 ChatGPT-User", cu["declared_allowed"], False)
        c.eq("ChatGPT-User 標為可能不理會 robots.txt", cu.get("robots_txt"), "may_ignore")
        c.true("可能不理會 robots.txt 的 bot 照樣實測", cu["live"].get("samples"), repr(cu["live"]))
        c.eq("照樣實測的結果是放行", cu["live"]["blocked"], False)
        c.eq("遵守 robots.txt 的 bot 被擋時仍不實測",
             bot(d, "PerplexityBot")["live"]["reason"], "declared-disallowed")
        # reason 是給人讀的說明(其中兩種只有中文),reason_code 給程式判讀。
        # Apify Actor 靠它把結論寫成英文,不必去解析中文句子。
        c.eq("宣告已擋而不實測的代碼",
             bot(d, "PerplexityBot")["live"].get("reason_code"), "declared_disallowed")

        # --- 宣告層的 fallback:robots.txt 沒點名 Applebot 時,Apple 改照 Googlebot 的規則 ---
        ab = bot(d, "Applebot")
        c.eq("Applebot 照 Googlebot 的規則判為封鎖", ab["declared_allowed"], False)
        c.eq("寫明是依哪個 bot 的規則", ab.get("declared_via"), "Googlebot")
        c.eq("沒有 fallback 的 bot 不帶 declared_via", bot(d, "OAI-SearchBot").get("declared_via"), None)

        # --- 爬蟲:實測層(只看 robots.txt 的工具抓不到這兩項) ---
        pu = bot(d, "Perplexity-User")["live"]
        c.eq("偵測到差別待遇 (404 vs 200)", pu["blocked"], True)
        c.true("差別待遇的原因有寫明", "差別待遇" in pu["reason"], pu["reason"])
        c.eq("差別待遇的代碼", pu.get("reason_code"), "differential_status")

        da = bot(d, "DuckAssistBot")["live"]
        c.eq("偵測到差別供稿 (內容量過少)", da["blocked"], True)
        c.true("差別供稿的原因有寫明", "差別供稿" in da["reason"], da["reason"])
        c.eq("差別供稿的代碼", da.get("reason_code"), "differential_size")

        c.eq("正常 bot 未被誤判為封鎖",
             bot(d, "OAI-SearchBot")["live"]["blocked"], False)
        c.eq("放行的代碼", bot(d, "OAI-SearchBot")["live"].get("reason_code"), "ok")

        # --- 機率性阻擋的複驗(單次探測會把擲硬幣結果寫成事實) ---
        am = bot(d, "Amazonbot")["live"]
        c.eq("間歇性阻擋不被斷言為封鎖", am["blocked"], None)
        c.eq("間歇性阻擋標記為不一致", am["consistent"], False)
        c.true("間歇性阻擋有複驗多次", am["samples"] >= 2, f"samples={am['samples']}")
        c.true("複驗次數少於總次數", 0 < am["blocked_samples"] < am["samples"],
               f"{am['blocked_samples']}/{am['samples']}")
        c.true("間歇性阻擋的原因有寫明", "間歇" in am["reason"], am["reason"])
        c.eq("間歇性阻擋的代碼", am.get("reason_code"), "intermittent")
        c.eq("一致的封鎖仍標為一致", bot(d, "Perplexity-User")["live"]["consistent"], True)

        # --- 靜態主內容(無條件量測,不依賴 Playwright) ---
        st = d["static_content"]
        c.eq("有內容的頁面判為 ok", st["state"], "ok")
        c.true("靜態主內容有字數", st["main_chars"] > 500, f"{st['main_chars']} 字元")
        c.eq("有內容的頁面不判為 JavaScript 空殼", st.get("likely_js_shell"), False)
        c.eq("JSON-LD 不算可執行的 script", st.get("script_count"), 0)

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
        # repo 版旁邊有 audit_extras.py,必須真的載入它。若匯入悄悄失敗,原因會變成
        # 「此安裝不含選配模組」,plugin 使用者會在不知情下失去渲染比對與 CWV。
        c.true("repo 版有載入 audit_extras(原因是缺 key,不是缺模組)",
               "CRUX_API_KEY" in d["core_web_vitals"]["reason"],
               d["core_web_vitals"]["reason"])

        print("\n[2] 報告產生器")
        rep = tmp / "static.html"
        subprocess.run([sys.executable, str(SCRIPTS / "build_report.py"),
                        str(tmp / "static.json"), str(rep)],
                       check=True, capture_output=True, timeout=120)
        html = rep.read_text(encoding="utf-8")
        c.true("報告產生成功且非空", len(html) > 3000, f"{len(html)} bytes")
        c.true("報告分開呈現檢索型與訓練型",
               "檢索型" in html and "訓練型" in html)
        # 訓練型通常不影響可見度,但 Google-Extended 例外:它也控制 Gemini App 等產品的
        # grounding。標題一概寫「擋掉不影響可見度」,報告就會和資料、SKILL.md 矛盾。
        c.true("訓練型標題不再一概宣稱擋掉不影響可見度", "擋掉不影響可見度" not in html)
        c.true("報告寫出 Google-Extended 的可見度代價",
               "Google-Extended" in html and "grounding" in html)

        def row_of(page: str, ua: str) -> str:
            part = page.split(f"<code>{ua}</code>", 1)
            return part[1].split("</tr>", 1)[0] if len(part) == 2 else ""

        cu_row = row_of(html, "ChatGPT-User")
        c.true("ChatGPT-User 那一列寫明 robots.txt 的封鎖可能無效", "可能不理會" in cu_row, cu_row)
        c.true("ChatGPT-User 那一列附上實測結果", "放行" in cu_row, cu_row)
        ab_row = row_of(html, "Applebot")
        c.true("Applebot 那一列寫明依 Googlebot 的規則", "依 Googlebot 規則" in ab_row, ab_row)
        # 放行數只算真的擋住的:ChatGPT-User 實測放行,不能因為 robots.txt 寫了封鎖就扣掉
        retr = [b for b in d["bots"] if b["purpose"] == "retrieval"]
        really_blocked = {"PerplexityBot", "Googlebot", "Applebot", "Perplexity-User", "DuckAssistBot"}
        reach = f"{len(retr) - len(really_blocked)}/{len(retr)}"
        c.true("檢索型放行數只扣掉真的擋住的 bot", reach in html, reach)
        c.true("報告未引入綜合評分", "不提供綜合分數" in html)
        c.true("報告支援深色模式", "prefers-color-scheme" in html)

        print("\n[3] CSR 空殼:沒有 Chromium 也必須抓到")
        # 這是 2026-08-24 對 104.com.tw 實跑時漏掉的案例。當時 --skip-render,
        # 靜態主內容 0 字元,報告首頁卻大字寫「檢索型 Bot 放行 6/10」——
        # 對所有 AI 爬蟲 100% 隱形的站拿到了綠燈。空殼偵測不能掛在可選相依上。
        ds = run_audit(f"{base}/shell.html", tmp / "shell.json", ["--skip-render"])
        sc = ds["static_content"]
        c.eq("CSR 空殼判為 empty", sc["state"], "empty")
        c.true("空殼的主內容字數極低", sc["main_chars"] < 200, f"{sc['main_chars']} 字元")
        c.eq("空殼站每個 bot 仍拿到 200(這正是危險之處)",
             bot(ds, "OAI-SearchBot")["live"]["status"], 200)
        c.eq("狀態碼 200 不等於讀得到內容",
             bot(ds, "OAI-SearchBot")["live"]["blocked"], False)
        # 字數少只說明內容少;要說它是 CSR 空殼、建議 SSR,得在 HTML 裡找到證據
        c.eq("空殼判為可能是 JavaScript 空殼", sc.get("likely_js_shell"), True)
        signals = sc.get("js_app_signals") or []
        c.true("證據含空的掛載點 #app", "empty-mount:#app" in signals, repr(signals))
        c.true("證據含要求開啟 JavaScript 的 noscript", "asks-for-js:noscript" in signals,
               repr(signals))
        c.true("證據含把內容塞進 #app 的 script", "script-fills:#app" in signals, repr(signals))
        c.true("有證據時才建議 SSR", "SSR" in sc["note"], sc["note"])

        reps = tmp / "shell.html"
        subprocess.run([sys.executable, str(SCRIPTS / "build_report.py"),
                        str(tmp / "shell.json"), str(reps)],
                       check=True, capture_output=True, timeout=120)
        shtml = reps.read_text(encoding="utf-8")
        c.true("報告把空殼警語擺在放行數字之前",
               "不代表讀得到內容" in shtml,
               "警語缺失,報告會被讀成好消息")
        c.true("空殼警語出現在爬蟲可達性一節之前",
               shtml.index("不代表讀得到內容") < shtml.index("AI 爬蟲可達性"))

        print("\n[4] 本來就短的靜態頁不能被說成 CSR 空殼")
        # 2026-12-06 實跑 example.com:主內容 156 字元、沒有任何 JavaScript,舊版的 note
        # 卻寫「這通常是 CSR 單頁應用,修法是導入 SSR」,SKILL.md 也跟著建議 SSR。
        # 字數門檻照舊(state 仍是 empty),但沒有 JavaScript 證據就不能說它是空殼。
        # 這一段只看靜態內容,用 --skip-probe 省掉每個 bot 的實測請求。
        fast = ["--skip-render", "--skip-probe"]
        dsh = run_audit(f"{base}/short.html", tmp / "short.json", fast)
        sh = dsh["static_content"]
        c.eq("短頁面的字數判定不變(仍是 empty)", sh["state"], "empty")
        c.eq("沒有 script 的短頁面不判為 JavaScript 空殼", sh.get("likely_js_shell"), False)
        c.eq("沒有 script 的短頁面找不到任何 JavaScript 證據", sh.get("js_app_signals"), [])
        c.eq("可執行的 script 數為 0", sh.get("script_count"), 0)
        c.eq("跳過實測的代碼",
             bot(dsh, "OAI-SearchBot")["live"].get("reason_code"), "skipped")
        c.true("note 說明它不是 CSR 空殼", "不是 CSR 空殼" in sh["note"], sh["note"])
        c.true("note 不建議導入 SSR", "修法是導入 SSR" not in sh["note"], sh["note"])

        repsh = tmp / "short.html"
        subprocess.run([sys.executable, str(SCRIPTS / "build_report.py"),
                        str(tmp / "short.json"), str(repsh)],
                       check=True, capture_output=True, timeout=120)
        shhtml = repsh.read_text(encoding="utf-8")
        c.true("報告不對短靜態頁示警「放行不代表讀得到內容」",
               "不代表讀得到內容" not in shhtml, "短頁面被當成空殼示警")
        c.true("報告仍寫出短頁面的 note", "不是 CSR 空殼" in shhtml)

        # 真實的短頁面多半帶著追蹤碼,它們會改 DOM,但不是內容靠 JavaScript 才出現的證據
        dsa = run_audit(f"{base}/short-analytics.html", tmp / "short-analytics.json", fast)
        sa = dsa["static_content"]
        c.eq("帶追蹤碼的短頁面字數判定不變(仍是 empty)", sa["state"], "empty")
        c.eq("帶追蹤碼的短頁面數得到 2 個 script", sa.get("script_count"), 2)
        c.eq("追蹤碼與填年份的 script 不算 JavaScript 證據", sa.get("js_app_signals"), [])
        c.eq("帶追蹤碼的短頁面不判為 JavaScript 空殼", sa.get("likely_js_shell"), False)
        c.true("帶追蹤碼的短頁面 note 不建議導入 SSR", "修法是導入 SSR" not in sa["note"],
               sa["note"])

        # csr.html 的 <main id="app"> 有一句靜態文字,內容靠 inline script 塞進 #app
        dcs = run_audit(f"{base}/csr.html", tmp / "csr-static.json", fast)
        cs = dcs["static_content"]
        c.eq("csr.html 字數判定不變(仍是 empty)", cs["state"], "empty")
        c.eq("csr.html 判為可能是 JavaScript 空殼", cs.get("likely_js_shell"), True)
        c.true("csr.html 的證據是 script 把內容塞進 #app",
               "script-fills:#app" in (cs.get("js_app_signals") or []),
               repr(cs.get("js_app_signals")))

        if want_render:
            print("\n[5] 渲染落差 (csr.html,需要 Chromium)")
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
            print("\n[5] 渲染落差:略過(加 --with-render 啟用)")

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
