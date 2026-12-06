#!/usr/bin/env python3
"""把 audit.py 的 JSON 轉成單一 HTML 報告檔(純標準函式庫,無相依)。

報告是這個專案的行銷資產:它會被截圖、貼進簡報、轉傳出去。
所以刻意做兩件事 ——
  1. 不給綜合分數。每個訊號都標明依據,能指回一段可讀的程式碼。
     黑盒分數是同類工具最不被信任的地方,不做才是差異化。
  2. 明確區分「宣告層」與「實測層」、「訓練用」與「檢索用」bot。
     混為一談會產出錯誤建議,那比沒有建議更糟。
"""

from __future__ import annotations

import html
import json
import sys
from pathlib import Path

CSS = """
:root{--bg:#fbfbfa;--fg:#1a1a19;--muted:#6b6b66;--line:#e4e4e0;--card:#fff;
--ok:#1c7c4a;--warn:#a86500;--bad:#b3261e;--info:#3b5bdb;--accent:#141413}
@media (prefers-color-scheme:dark){:root{--bg:#141413;--fg:#eeeeec;--muted:#9a9a94;
--line:#2c2c2a;--card:#1c1c1a;--ok:#6ec08e;--warn:#e0a94a;--bad:#e8776d;--info:#8ba4f9;--accent:#eeeeec}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.65 -apple-system,BlinkMacSystemFont,
"Segoe UI","Noto Sans TC","PingFang TC",sans-serif;-webkit-font-smoothing:antialiased}
.wrap{max-width:920px;margin:0 auto;padding:48px 24px 96px}
h1{font-size:26px;letter-spacing:-.02em;margin:0 0 6px}
h2{font-size:17px;margin:44px 0 14px;padding-bottom:8px;border-bottom:1px solid var(--line);
letter-spacing:-.01em}
h3{font-size:14px;margin:24px 0 8px;color:var(--muted);font-weight:600;
text-transform:uppercase;letter-spacing:.06em}
.sub{color:var(--muted);font-size:13px;margin:0 0 4px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:16px 18px;margin:12px 0}
table{width:100%;border-collapse:collapse;font-size:13.5px}
.scroll{overflow-x:auto;border:1px solid var(--line);border-radius:10px;background:var(--card)}
th,td{text-align:left;padding:9px 12px;border-bottom:1px solid var(--line);vertical-align:top}
th{font-weight:600;color:var(--muted);font-size:12px;text-transform:uppercase;letter-spacing:.05em;
white-space:nowrap}
tr:last-child td{border-bottom:none}
.tag{display:inline-block;padding:1px 8px;border-radius:999px;font-size:11.5px;font-weight:600;
border:1px solid currentColor;white-space:nowrap}
.ok{color:var(--ok)}.warn{color:var(--warn)}.bad{color:var(--bad)}.na{color:var(--muted)}
.note{color:var(--muted);font-size:12.5px;margin-top:6px}
code{font:12.5px ui-monospace,SFMono-Regular,Menlo,monospace;background:var(--line);
padding:1px 5px;border-radius:4px}
.kv{display:flex;gap:10px;flex-wrap:wrap;margin:0}
.kv div{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:10px 14px;flex:1 1 150px}
.kv b{display:block;font-size:20px;letter-spacing:-.02em;margin-top:2px}
.kv span{font-size:11.5px;color:var(--muted);text-transform:uppercase;letter-spacing:.05em}
footer{margin-top:56px;padding-top:16px;border-top:1px solid var(--line);color:var(--muted);font-size:12.5px}
"""


def esc(v) -> str:
    return html.escape(str(v))


def tag(cls: str, text: str) -> str:
    return f'<span class="tag {cls}">{esc(text)}</span>'


def bot_verdict(row: dict) -> str:
    live = row.get("live", {})
    if row["declared_allowed"] is False:
        # robots.txt 沒點名這個 bot、改照另一個 bot 的規則時,要寫出依據,
        # 否則站方會以為報告錯了:robots.txt 裡明明沒寫到它
        via = f"（依 {row['declared_via']} 規則）" if row.get("declared_via") else ""
        if row.get("robots_txt") != "may_ignore":
            return tag("bad", f"robots.txt 封鎖{via}")
        # 官方說可能不理會 robots.txt 的 bot,宣告層的封鎖不一定有效,判定看實測
        return tag("warn", f"robots.txt 寫了封鎖，但這個 bot 可能不理會{via}") + " " + live_verdict(live)
    return live_verdict(live)


def live_verdict(live: dict) -> str:
    n, k = live.get("samples"), live.get("blocked_samples")
    # 抽樣比例一律顯示,包含 0/3。這是報告裡唯一能重現的東西——
    # 判定類別會在邊界翻轉(k==n 和 k<n 只差一個樣本),比例不會。
    ratio = f"（{k}/{n} 次被擋）" if n and n > 1 else ""

    if live.get("blocked") is True:
        return tag("bad", f"實測封鎖 · {live.get('reason','')}{ratio}")
    # 複驗結果不一致。這不是「放行」也不是「封鎖」,不能塞進其中一邊,
    # 否則報告會把一個擲硬幣的結果印成是非題。
    if live.get("consistent") is False:
        return tag("warn", f"間歇性阻擋{ratio}")
    if live.get("blocked") is None:
        return tag("na", "未實測")
    return tag("ok", f"放行{ratio}")


def render(d: dict) -> str:
    t = d["target"]
    bots = d["bots"]
    retrieval = [b for b in bots if b["purpose"] == "retrieval"]
    training = [b for b in bots if b["purpose"] == "training"]

    def blocked(rows):
        # 可能不理會 robots.txt 的 bot,robots.txt 的封鎖不算數,只看實測
        return [r for r in rows
                if (r["declared_allowed"] is False and r.get("robots_txt") != "may_ignore")
                or r.get("live", {}).get("blocked") is True]

    r_blocked = blocked(retrieval)
    r_flaky = [r for r in retrieval if r.get("live", {}).get("consistent") is False]
    gap = d["render_gap"]
    sd = d["structured_data"]
    # 舊版 JSON 沒有這個欄位,不能假設它一定在
    static = d.get("static_content") or {}

    # KPI:只放能直接指回程式碼的數字,不做加權合成
    cov = gap.get("sentence_coverage")
    reach = f"{len(retrieval)-len(r_blocked)-len(r_flaky)}/{len(retrieval)}"
    if r_flaky:
        reach += f" (+{len(r_flaky)} 間歇)"
    kpi = [
        ("檢索型 Bot 放行", reach),
        # 這一格以前在 --skip-render 時是「未量測」,而那正是最需要示警的情況。
        # 改用無條件量到的靜態主內容字數,任何模式下都有數字。
        ("靜態主內容", f'{static.get("main_chars", "—")} 字元'),
        ("靜態內容涵蓋率", f"{cov*100:.0f}%" if cov is not None else "需 Playwright"),
        ("結構化資料實體", str(sd["entity_count"])),
        ("JSON-LD 語法錯誤", str(len(sd["parse_errors"]))),
    ]

    P = []
    A = P.append
    A(f'<!doctype html><html lang="zh-Hant"><head><meta charset="utf-8">'
      f'<meta name="viewport" content="width=device-width,initial-scale=1">'
      f'<title>AEO 技術稽核 · {esc(t["origin"])}</title><style>{CSS}</style></head><body><div class="wrap">')
    A(f'<h1>AEO 技術稽核報告</h1>')
    A(f'<p class="sub"><code>{esc(t["url"])}</code></p>')
    A(f'<p class="sub">稽核時間 {esc(d["audited_at"])} · Bot 清單複核日 {esc(d["bot_list_reviewed"])} '
      f'· 回應狀態 {esc(t["final_status"])}</p>')

    A('<div class="kv" style="margin-top:20px">')
    for label, val in kpi:
        A(f'<div><span>{esc(label)}</span><b>{esc(val)}</b></div>')
    A('</div>')
    A('<p class="note">本報告不提供綜合分數。每個數字都對應一段可讀的量測程式碼，'
      '加權合成會讓結論無法被稽核，這正是同類工具最不被信任的地方。</p>')

    # 空殼站的警語必須擋在所有數字前面。爬蟲拿得到 200 卻讀不到半個字時,
    # 上面那格「放行 n/10」會被讀成好消息,而那是這份報告可能犯的最大的錯。
    # 但本來就短的靜態頁不是空殼:爬蟲讀到的就是全部內容,不能說它「等同空白頁」。
    # 舊版 JSON 沒有 likely_js_shell,沿用以前只看字數的判斷。
    if static.get("state") == "empty" and static.get("likely_js_shell", True):
        A('<div class="card" style="border-color:var(--bad)">'
          '<b>先看這一項：上面的「放行」不代表讀得到內容。</b><br>'
          f'{esc(static.get("note",""))}<br>'
          '狀態碼 200 只證明「連得上」。AI 爬蟲不執行 JavaScript，'
          '對它們來說這個網址等同空白頁，因此爬蟲可達性那一節的綠燈'
          '<b>在修好這件事之前沒有意義</b>。</div>')
    elif static.get("state") in ("empty", "thin"):
        A(f'<div class="card" style="border-color:var(--warn)">{esc(static.get("note",""))}</div>')

    # --- Bot ---
    A('<h2>一、AI 爬蟲可達性</h2>')
    A('<p class="note">分兩層看：<b>宣告層</b>是 robots.txt 寫了什麼，<b>實測層</b>是實際帶該 '
      'User-Agent 發請求拿到什麼。真實阻擋多半發生在 CDN 或 WAF，只看 robots.txt 會漏判。</p>')
    conf = d.get("probe_confirmations", 1)
    if conf > 1:
        A(f'<p class="note">每個 bot 都探測 {conf} 次。CDN 的 bot 偵測是<b>機率性</b>的'
          f'——同一個 User-Agent 間隔探測可能一次 403、一次 200——單次結果無法重現。'
          f'因此每一格都附上「幾次被擋」。<b>比例才是可重現的部分</b>，'
          f'判定類別在邊界（全擋 vs 部分擋）只差一個樣本就會翻面。'
          f'標為<span class="tag warn">間歇性阻擋</span>者既不是放行也不是封鎖。</p>')
    else:
        A('<p class="note">本次每個 bot 只探測一次（<code>--confirm 1</code>）。'
          'CDN 的機率性阻擋會讓單次結果無法重現，'
          '<b>此模式下的判定不足以拿來對客戶下結論</b>。</p>')
    if not d["robots_txt_present"]:
        A('<div class="card">找不到 robots.txt（狀態 '
          f'{esc(d["robots_txt"]["status"])}）。依標準視為全部放行，但建議明確建立一份，'
          '否則爬取行為完全不受控。</div>')

    A('<h3>檢索型 — 直接決定 AI 可見度</h3>')
    A('<div class="scroll"><table><tr><th>Bot</th><th>廠商</th><th>影響</th>'
      '<th>判定</th><th>實測狀態碼</th></tr>')
    for b in retrieval:
        A(f'<tr><td><code>{esc(b["ua"])}</code></td><td>{esc(b["vendor"])}</td>'
          f'<td>{esc(b["impact"])}</td><td>{bot_verdict(b)}</td>'
          f'<td>{esc(b.get("live",{}).get("status") or "—")}</td></tr>')
    A('</table></div>')

    A('<h3>訓練型 — 屬版權與資料治理決策</h3>')
    A('<p class="note">擋掉這類 bot 不會讓品牌從 AI 答案裡消失。'
      '把這兩類混為一談，就會產生「建議開放 GPTBot 以提升 AI 可見度」這種錯誤建議。'
      '開放與否應由法務與內容策略決定，不是 AEO 決定。'
      '例外是 <code>Google-Extended</code>：擋掉它不影響 Google 搜尋與 AI Overviews，'
      '但內容會退出 Gemini App 等 Google 生成式 AI 產品（搜尋除外）的 grounding。'
      '這是取捨，同樣交由法務決定。</p>')
    A('<div class="scroll"><table><tr><th>Bot</th><th>廠商</th><th>判定</th></tr>')
    for b in training:
        A(f'<tr><td><code>{esc(b["ua"])}</code></td><td>{esc(b["vendor"])}</td>'
          f'<td>{bot_verdict(b)}</td></tr>')
    A('</table></div>')

    # --- Render ---
    A('<h2>二、SSR / CSR 渲染落差</h2>')
    if not gap.get("measured"):
        A(f'<div class="card">未量測：{esc(gap.get("reason",""))}<div class="note">'
          '此項需要 Playwright，量的是「瀏覽器看得到、爬蟲看不到」的差額。'
          f'缺少它時仍會量靜態主內容字數（本次 {esc(static.get("main_chars","—"))} 字元），'
          '空殼站不會因此漏判；但無法得知被藏起來的內容有多少。</div></div>')
    else:
        A('<p class="note">Googlebot 會執行 JavaScript，但多數 AI 檢索型 bot 不會。'
          '因此「渲染後才出現的內容」對 AI 而言等同不存在。下方以句子為單位計算，'
          '比單純的字元數比例更能反映實際損失。</p>')
        A('<div class="scroll"><table>')
        A(f'<tr><th>靜態 HTML 主內容字數</th><td>{gap["static_main_chars"]:,}</td></tr>')
        A(f'<tr><th>渲染後主內容字數</th><td>{gap["rendered_main_chars"]:,}</td></tr>')
        A(f'<tr><th>字數比例</th><td>{gap["static_to_rendered_ratio"]}</td></tr>')
        A(f'<tr><th>渲染後句子數</th><td>{gap["rendered_sentence_count"]}</td></tr>')
        A(f'<tr><th>靜態抓不到的句子</th><td>{gap["sentences_missing_from_static"]}</td></tr>')
        A(f'<tr><th>句子涵蓋率</th><td>{cov*100:.1f}%</td></tr>' if cov is not None else '')
        A('</table></div>')
        if gap["missing_samples"]:
            A('<h3>AI 抓不到的內容範例</h3><div class="card">')
            for s in gap["missing_samples"]:
                A(f'<p style="margin:6px 0">· {esc(s[:220])}</p>')
            A('</div>')

    # --- Schema ---
    A('<h2>三、結構化資料</h2>')
    rows = [
        ("Organization 實體", sd["has_organization"]),
        ("Organization 具 @id", sd["organization_has_id"]),
        ("FAQPage 實體", sd["has_faqpage"]),
    ]
    A('<div class="scroll"><table><tr><th>項目</th><th>狀態</th></tr>')
    for label, val in rows:
        A(f'<tr><td>{esc(label)}</td><td>{tag("ok","有") if val else tag("warn","無")}</td></tr>')
    A(f'<tr><td>sameAs 外部權威連結</td><td>{sd["same_as_count"]} 筆</td></tr>')
    A(f'<tr><td>偵測到的型別</td><td>{esc(", ".join(sd["types"]) or "—")}</td></tr>')
    A('</table></div>')
    if sd["parse_errors"]:
        A('<div class="card"><b class="bad">JSON-LD 語法錯誤</b><div class="note">'
          '語法錯誤的區塊會被搜尋引擎整塊忽略，等同不存在。</div>')
        for e in sd["parse_errors"]:
            A(f'<p style="margin:6px 0"><code>block {esc(e["block"])}</code> {esc(e["error"])}</p>')
        A('</div>')
    if sd["faq_answers_not_in_visible_text"]:
        A('<div class="card"><b class="warn">FAQ 答案未出現在可見內容中</b><div class="note">'
          '結構化資料與可見內容不一致時，Google 會忽略該標記；LLM 也讀不到對應上下文。</div>')
        for m in sd["faq_answers_not_in_visible_text"][:5]:
            A(f'<p style="margin:6px 0">· {esc(m["question"])}</p>')
        A('</div>')
    A('<p class="note">提醒：FAQPage 的 Google 富摘要自 2023 年起已大幅限縮，'
      '實質僅保留政府與醫療類網站。它現在的主要價值是<b>供 LLM 讀取</b>，'
      '不應對客戶承諾搜尋結果外觀會改變。</p>')

    # --- CWV ---
    A('<h2>四、Core Web Vitals（獨立指標）</h2>')
    A('<p class="note">LCP / INP / CLS 是使用者體驗訊號。AI 檢索 bot 不執行互動、不感知版面位移，'
      '因此這組數字與 AI 可見度<b>沒有直接因果關係</b>，刻意不併入前述判讀。</p>')
    cwv = d["core_web_vitals"]
    if not cwv.get("available"):
        A(f'<div class="card">{esc(cwv.get("reason",""))}</div>')
    else:
        A(f'<p class="note">資料來源：{esc(cwv["source"])}</p>')
        A('<div class="scroll"><table><tr><th>指標</th><th>p75</th><th>門檻</th></tr>')
        for label, thr in (("LCP", "< 2500 ms"), ("INP", "< 200 ms"), ("CLS", "< 0.1")):
            v = cwv["metrics"].get(label, {}).get("p75", "—")
            A(f'<tr><td>{label}</td><td>{esc(v)}</td><td>{thr}</td></tr>')
        A('</table></div>')

    A('<footer>本報告為單一時間點的快照。AI 引擎的回答具非決定性，'
      '單次量測無法代表趨勢；持續監測與競品引用佔比需要時序資料。<br>'
      f'由開源工具 aeo-technical-audit 產出 · 方法論與已知限制見 '
      f'references/methodology.md</footer>')
    A('</div></body></html>')
    return "".join(P)


def main() -> int:
    if len(sys.argv) < 2:
        print("用法: build_report.py <audit.json> [輸出.html]", file=sys.stderr)
        return 1
    src = Path(sys.argv[1])
    data = json.loads(src.read_text(encoding="utf-8"))
    out = Path(sys.argv[2]) if len(sys.argv) > 2 else src.with_suffix(".html")
    out.write_text(render(data), encoding="utf-8")
    print(str(out.resolve()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
