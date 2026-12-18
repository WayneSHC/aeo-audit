#!/usr/bin/env python3
"""把一份可見度量測結果轉成一頁 HTML 診斷摘要(純標準函式庫,無相依)。

用法: build_summary.py <aeo-visibility.json> [-o 輸出.html] [--name 店名]
                       [--image 截圖.png[::說明]]... [--cta 文字]

這一頁是寄給代理商的第一份東西:店家在 AI 回答裡被提到幾次、AI 引用了誰、
AI 從哪類來源得知。在瀏覽器打開後可以直接印成 A4 PDF。

這支腳本只排版,不算新的數字:
  - 每個引擎的次數來自 compare_runs.engine_totals(),它用 compute_sov.summarize() 重算。
  - 最常引用的網站與來源類別來自 compute_sov 的 overall_share_of_voice() 與
    overall_source_categories(),由樣本重算,舊版的量測結果也能用。
ChatGPT、Gemini、Google AI 模式的畫面沒有 API 可抓,截圖由使用者提供,以 --image 嵌入。
"""

from __future__ import annotations

import argparse
import base64
import html
import json
import sys
from datetime import timedelta, timezone
from pathlib import Path

# 直接執行或測試以檔案路徑載入時,都要找得到同目錄的 compute_sov 與 compare_runs。
sys.path.insert(0, str(Path(__file__).resolve().parent))
from compare_runs import engine_totals, load_measurement, parse_time  # noqa: E402
from compute_sov import (  # noqa: E402
    SOURCE_CATEGORY_LABELS,
    classify_domain,
    domain_matches,
    overall_share_of_voice,
    overall_source_categories,
)

TAIWAN = timezone(timedelta(hours=8))   # 台灣沒有日光節約時間
ENGINE_LABELS = {"openai": "OpenAI", "chatgpt": "ChatGPT", "perplexity": "Perplexity",
                 "gemini": "Gemini"}
IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
               ".webp": "image/webp"}
# 舊版量測結果沒有 measurement_caveat 時用這一句。plugin 版 measure.py 寫的是同一個意思。
DEFAULT_CAVEAT = "本結果為 API 代理量測，不等同使用者在 AI 產品上實際看到的答案。"
DEFAULT_CTA = "想看每一題的 AI 回答原文與引用來源，請回覆索取完整報告。"
# SKILL.md「報告怎麼寫」規定每份報告都要保留的結尾句。
CLOSING = "本結果為代理量測，且為單一時間點的快照；AI 回答具非決定性，趨勢判讀需要多次量測。"
# 「未分類」包含競品官網與所有不在表上的網站,不能拿來下結論;品牌官網另有一欄。
HIDDEN_CATEGORIES = {"brand", "unclassified"}


def summary_data(doc: dict, name: str | None = None, top: int = 5) -> dict:
    brands = doc.get("brand_domains") or [doc.get("brand_domain", "")]
    results = doc.get("results", [])
    t = parse_time(doc.get("measured_at"))
    totals = engine_totals(doc)
    sov = overall_share_of_voice(results, 25)
    others = [(d, n) for d, n in sov if not any(domain_matches(d, b) for b in brands)][:top]
    overall = overall_source_categories(results)
    order = list(SOURCE_CATEGORY_LABELS)
    cats = sorted(((k, n) for k, n in overall["samples"].items()
                   if n and k not in HIDDEN_CATEGORIES),
                  key=lambda kv: (-kv[1], order.index(kv[0])))
    return {
        "name": name or next(iter(doc.get("brand_names") or []), "") or brands[0],
        "date": t.astimezone(TAIWAN).date().isoformat() if t else "",
        "queries": len(results),
        "samples_per_cell": doc.get("samples_per_query_per_engine"),
        "engines": [{"engine": e, "label": ENGINE_LABELS.get(e, e), "usable": v["usable_samples"],
                     "mentioned": v["mentioned_samples"], "cited": v["cited_samples"]}
                    for e, v in totals.items()],
        # example.invalid 是文件教的「沒有官網」填法:這時引用率量不到東西,不能寫成 0 次。
        "has_website": not all(b.endswith(".invalid") for b in brands),
        "all_usable": overall["usable_samples"],
        "top_domains": [{"domain": d, "category": (c := classify_domain(d, brands)),
                         "label": SOURCE_CATEGORY_LABELS[c], "samples": n} for d, n in others],
        "categories": [{"key": k, "label": SOURCE_CATEGORY_LABELS[k], "samples": n}
                       for k, n in cats],
        # PR #11 之前的量測結果沒有這個欄位,「AI 從哪類來源得知」那一段會整段消失。
        "categories_recorded": any("cited_source_categories" in s
                                   for r in results for e in r["engines"].values()
                                   for s in e["samples"] if "error" not in s),
        "caveat": doc.get("measurement_caveat") or DEFAULT_CAVEAT,
    }


def parse_image_arg(arg: str) -> tuple[Path, str]:
    path, _, caption = arg.partition("::")
    return Path(path), caption


def image_data_uri(path: Path) -> str:
    mime = IMAGE_TYPES.get(path.suffix.lower())
    if not mime:
        raise ValueError(f"不支援的圖檔格式 {path.suffix or '（沒有副檔名）'}，"
                         f"只收 {'、'.join(IMAGE_TYPES)}")
    return f"data:{mime};base64," + base64.b64encode(path.read_bytes()).decode("ascii")


CSS = """
:root{--fg:#1a1a19;--muted:#6b6b66;--line:#e4e4e0;--card:#fff;--bg:#fbfbfa;--accent:#b3261e}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font:14px/1.6 -apple-system,
BlinkMacSystemFont,"Segoe UI","Noto Sans TC","PingFang TC",sans-serif}
.page{max-width:794px;margin:0 auto;padding:36px 32px 48px;background:var(--card)}
h1{font-size:22px;margin:0 0 4px;letter-spacing:-.01em}
h2{font-size:14px;margin:22px 0 8px;padding-bottom:6px;border-bottom:1px solid var(--line)}
.sub{color:var(--muted);font-size:12.5px;margin:0}
table{width:100%;border-collapse:collapse;font-size:13.5px}
td{padding:6px 8px;border-bottom:1px solid var(--line);vertical-align:top}
tr:last-child td{border-bottom:none}
td.num{white-space:nowrap}
.zero{color:var(--accent);font-weight:600}
.muted{color:var(--muted)}
figure{margin:12px 0}
figure img{max-width:100%;border:1px solid var(--line);border-radius:6px}
figcaption{color:var(--muted);font-size:12px;margin-top:4px}
.cta{margin-top:22px;font-weight:600}
footer{margin-top:14px;color:var(--muted);font-size:11.5px;line-height:1.5}
@page{size:A4;margin:12mm}
@media print{body{background:#fff}.page{max-width:none;padding:0}
figure{break-inside:avoid}figure img{max-height:95mm}}
"""


def _esc(v) -> str:
    return html.escape(str(v), quote=True)


def _engine_rows(d: dict) -> str:
    rows = []
    for e in d["engines"]:
        n = e["usable"]
        if n == 0:
            rows.append(f'<tr><td>{_esc(e["label"])}</td>'
                        '<td class="muted" colspan="2">沒有可用的回答</td></tr>')
            continue
        mention = f'提到你 {e["mentioned"]}/{n} 次'
        cite = (f'引用你的網站 {e["cited"]}/{n} 次' if d["has_website"]
                else "沒有官網，未量")
        cls_m = ' class="num zero"' if e["mentioned"] == 0 else ' class="num"'
        cls_c = (' class="num zero"' if d["has_website"] and e["cited"] == 0
                 else ' class="num"')
        rows.append(f'<tr><td>{_esc(e["label"])}</td><td{cls_m}>{_esc(mention)}</td>'
                    f'<td{cls_c}>{_esc(cite)}</td></tr>')
    return "".join(rows)


def render(data: dict, images: list[tuple[str, str]], cta: str) -> str:
    d, total = data, data["all_usable"]
    n_eng = len(d["engines"])
    scale = (f'{d["queries"]} 題 × 每題 {d["samples_per_cell"]} 次 × {n_eng} 個引擎，'
             f'共 {total} 次可用回答')
    # 中英之間才留半形空格:「好設計在 AI」「Good Design 在 AI」。
    gap = " " if d["name"][-1:].isascii() and d["name"][-1:].isalnum() else ""
    P: list[str] = []
    A = P.append
    A('<!doctype html><html lang="zh-Hant-TW"><head><meta charset="utf-8">')
    A('<meta name="viewport" content="width=device-width,initial-scale=1">')
    A(f'<title>{_esc(d["name"])} AI 能見度摘要</title><style>{CSS}</style></head>')
    A('<body><div class="page">')
    A(f'<h1>{_esc(d["name"])}{gap}在 AI 回答裡的能見度</h1>')
    A(f'<p class="sub">量測日期 {_esc(d["date"] or "不明")} · 代理量測 · {_esc(scale)}</p>')
    A('<h2>AI 會不會提到你</h2><table>')
    A(_engine_rows(d))
    A('</table>')
    if d["top_domains"]:
        A('<h2>AI 最常引用的網站</h2><table>')
        for i, t in enumerate(d["top_domains"], 1):
            A(f'<tr><td>{i}. {_esc(t["domain"])} <span class="muted">（{_esc(t["label"])}）</span>'
              f'</td><td class="num">出現在 {t["samples"]}/{total} 次回答</td></tr>')
        A('</table>')
    if d["categories"]:
        A('<h2>AI 從哪類來源得知</h2><table>')
        for c in d["categories"]:
            A(f'<tr><td>{_esc(c["label"])}</td>'
              f'<td class="num">{c["samples"]}/{total} 次回答引用</td></tr>')
        A('</table>')
    if images:
        A('<h2>實際畫面</h2>')
        for uri, caption in images:
            A(f'<figure><img src="{_esc(uri)}" alt="{_esc(caption or "截圖")}">')
            if caption:
                A(f'<figcaption>{_esc(caption)}</figcaption>')
            A('</figure>')
    if cta:
        A(f'<p class="cta">{_esc(cta)}</p>')
    A(f'<footer>{_esc(d["caveat"])}<br>{CLOSING}由開源工具 aeo-visibility-check 產出。</footer>')
    A('</div></body></html>\n')
    return "".join(P)


def _default_out(src: Path) -> Path:
    stem = src.name[:-5] if src.name.lower().endswith(".json") else src.name
    return src.with_name(stem + ".summary.html")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="一頁 AI 能見度診斷摘要")
    ap.add_argument("measurement")
    ap.add_argument("-o", "--out")
    ap.add_argument("--name", help="店名；預設取 --brand-names 的第一個")
    ap.add_argument("--image", action="append", default=[],
                    help="截圖，可重複；路徑::說明 可附說明文字")
    ap.add_argument("--cta", default=DEFAULT_CTA, help="頁尾的索取說明；給空字串就不顯示")
    try:
        args = ap.parse_args(argv)
    except SystemExit:
        return 2
    src = Path(args.measurement)
    try:
        doc = load_measurement(src)
        images = []
        for arg in args.image:
            path, caption = parse_image_arg(arg)
            images.append((image_data_uri(path), caption))
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    data = summary_data(doc, args.name)
    out = Path(args.out) if args.out else _default_out(src)
    try:
        out.write_text(render(data, images, args.cta), encoding="utf-8")
    except OSError as exc:
        print(f"error: 寫不出摘要：{exc}", file=sys.stderr)
        return 2
    if not data["categories_recorded"]:
        print("warning: 這份量測結果沒有記錄來源類別（舊版格式），摘要裡沒有"
              "「AI 從哪類來源得知」這一段。重新量測就會有。", file=sys.stderr)
    print(str(out.resolve()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
