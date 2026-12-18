#!/usr/bin/env python3
"""build_summary.py 的離線測試(僅用標準函式庫)。

一頁摘要是寄給代理商的第一份東西。每個數字都要來自 compute_sov 或
compare_runs.engine_totals,摘要腳本只負責排版;這裡驗數字有沒有取對、
該排除的有沒有排除,以及 HTML 有沒有正確跳脫。
"""

from __future__ import annotations

import base64
import importlib.util
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "skills" / "aeo-visibility-check" / "scripts"
TARGET = SCRIPTS / "build_summary.py"

# 1×1 透明 PNG
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII=")


def load():
    spec = importlib.util.spec_from_file_location("build_summary", TARGET)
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


def s(domains: list[str], mentioned: bool = False, cited: bool = False, cats=None) -> dict:
    out = {"brand_mentioned": mentioned, "brand_cited": cited, "cited_domains": domains}
    if cats is not None:
        out["cited_source_categories"] = cats
    return out


def make_doc(brands=("mybrand.tw",), names=("好設計", "Good Design")) -> dict:
    # 兩題、兩個引擎、每格 2 次,另有一筆失敗樣本。
    return {
        "measured_at": "2026-12-13T17:30:00+00:00",   # 台灣時間 12-14 01:30
        "measurement_caveat": "本結果為代理量測。",
        "brand_domain": brands[0],
        "brand_domains": list(brands),
        "brand_names": list(names),
        "samples_per_query_per_engine": 2,
        "results": [
            {"query": "台中北屯室內設計推薦", "engines": {
                "perplexity": {"samples": [
                    s(["ptt.cc", "hhh.com.tw", "rival.com.tw"], mentioned=True,
                      cats=["forum", "vertical", "unclassified"]),
                    s(["hhh.com.tw", "mybrand.tw"], mentioned=True, cited=True,
                      cats=["vertical", "brand"])]},
                "openai": {"samples": [
                    s(["rival.com.tw", "hhh.com.tw"], cats=["unclassified", "vertical"]),
                    {"error": "timeout"}]}}},
            {"query": "台中室內裝修費用", "engines": {
                "perplexity": {"samples": [
                    s(["blog.mybrand.tw", "dcard.tw"], cats=["brand", "forum"]),
                    s(["maps.google.com"], cats=["maps"])]},
                "openai": {"samples": [
                    s(["hhh.com.tw"], cats=["vertical"]),
                    s([], cats=[])]}}},
        ],
    }


def check_summary_data(c: Checker, m) -> None:
    d = m.summary_data(make_doc())
    c.eq("店名預設取第一個品牌名", d["name"], "好設計")
    c.eq("--name 覆寫店名", m.summary_data(make_doc(), name="別名")["name"], "別名")
    c.eq("沒有品牌名時用品牌網域", m.summary_data(make_doc(names=()))["name"], "mybrand.tw")
    c.eq("日期換成台灣時間", d["date"], "2026-12-14")
    c.eq("題數", d["queries"], 2)
    c.eq("每格次數", d["samples_per_cell"], 2)
    c.eq("每個引擎的次數來自 engine_totals,引擎名排序", d["engines"], [
        {"engine": "openai", "label": "OpenAI", "usable": 3, "mentioned": 0, "cited": 0},
        {"engine": "perplexity", "label": "Perplexity", "usable": 4, "mentioned": 2, "cited": 1},
    ])
    c.true("有官網", d["has_website"])
    c.eq("分母是所有引擎的可用樣本", d["all_usable"], 7)
    c.eq("最常引用的網站:排除品牌網域與其子網域,附類別", d["top_domains"], [
        {"domain": "hhh.com.tw", "category": "vertical", "label": "行業平台", "samples": 4},
        {"domain": "rival.com.tw", "category": "unclassified", "label": "未分類", "samples": 2},
        {"domain": "dcard.tw", "category": "forum", "label": "論壇與問答", "samples": 1},
        {"domain": "maps.google.com", "category": "maps", "label": "地圖與商家", "samples": 1},
        {"domain": "ptt.cc", "category": "forum", "label": "論壇與問答", "samples": 1},
    ])
    c.eq("top 參數限制筆數", len(m.summary_data(make_doc(), top=2)["top_domains"]), 2)
    c.eq("來源類別:排除品牌官網、未分類與 0 次,依次數排序", d["categories"], [
        {"key": "vertical", "label": "行業平台", "samples": 4},
        {"key": "forum", "label": "論壇與問答", "samples": 2},
        {"key": "maps", "label": "地圖與商家", "samples": 1},
    ])
    c.eq("免責說明照原文", d["caveat"], "本結果為代理量測。")
    no_site = m.summary_data(make_doc(brands=("example.invalid",)))
    c.false("品牌網域全是 .invalid:沒有官網", no_site["has_website"])
    c.true("多個品牌網域裡有一個真的:有官網",
           m.summary_data(make_doc(brands=("example.invalid", "mybrand.tw")))["has_website"])
    old = make_doc()
    old.pop("measurement_caveat")
    c.true("舊檔沒有免責說明時用預設的中文說明", "代理量測" in m.summary_data(old)["caveat"])
    bad_time = make_doc()
    bad_time["measured_at"] = "不明"
    c.eq("量測時間讀不懂時日期留空", m.summary_data(bad_time)["date"], "")
    c.true("有記錄來源類別", d.get("categories_recorded"))
    c.eq("舊版格式沒有記錄來源類別", m.summary_data(old_format_doc()).get("categories_recorded"),
         False)


def old_format_doc() -> dict:
    """PR #11 之前的量測結果:樣本沒有 cited_source_categories。"""
    d = make_doc()
    for row in d["results"]:
        for cell in row["engines"].values():
            for smp in cell["samples"]:
                smp.pop("cited_source_categories", None)
    return d


def check_render(c: Checker, m) -> None:
    d = m.summary_data(make_doc(names=("<b>A&B</b>",)))
    html = m.render(d, [], "請回覆")
    c.true("店名跳脫", "&lt;b&gt;A&amp;B&lt;/b&gt;" in html)
    c.false("沒有未跳脫的店名", "<b>A&B</b>" in html)
    c.true("寫明代理量測", "代理量測" in html)
    c.true("寫出提及次數", "提到你 2/4 次" in html)
    c.true("寫出引用次數", "引用你的網站 1/4 次" in html)
    c.true("寫出網站出現次數與分母", "4/7" in html)
    c.true("寫出類別名稱", "行業平台" in html)
    c.true("寫出 CTA", "請回覆" in html)
    c.true("有 A4 列印樣式", "@page" in html and "A4" in html)
    c.true("是完整的 HTML 文件", html.startswith("<!doctype html>") and html.rstrip().endswith("</html>"))
    no_site = m.render(m.summary_data(make_doc(brands=("example.invalid",))), [], "")
    c.true("沒有官網時寫明未量", "沒有官網，未量" in no_site)
    c.true("中文店名後不留空格", "<h1>好設計在 AI 回答裡的能見度</h1>"
           in m.render(m.summary_data(make_doc()), [], ""))
    c.true("英文店名後留半形空格", "<h1>Good Design 在 AI 回答裡的能見度</h1>"
           in m.render(m.summary_data(make_doc(), name="Good Design"), [], ""))
    page = m.render(m.summary_data(make_doc()), [], "")
    c.true("對外文字用全形標點", "，共 7 次可用回答" in page)
    c.true("類別名稱用全形括號", "（行業平台）" in page)
    c.false("沒有半形括號", "(行業平台)" in page)
    c.true("頁尾保留 SKILL.md 規定的結尾句",
           "本結果為代理量測，且為單一時間點的快照；AI 回答具非決定性，趨勢判讀需要多次量測。" in page)
    c.false("沒有官網時不寫引用 0 次", "引用你的網站 0/" in no_site)
    img = m.render(d, [("data:image/png;base64,AAAA", "OpenAI <只推薦別家>")], "")
    c.true("嵌入截圖", 'src="data:image/png;base64,AAAA"' in img)
    c.true("截圖說明跳脫", "OpenAI &lt;只推薦別家&gt;" in img)
    empty = make_doc()
    for row in empty["results"]:
        row["engines"]["openai"]["samples"] = [{"error": "x"}]
    c.true("某引擎沒有可用樣本時寫明",
           "沒有可用的回答" in m.render(m.summary_data(empty), [], ""))


def check_images(c: Checker, m) -> None:
    c.eq("路徑::說明 拆開", m.parse_image_arg("a b.png::ChatGPT 畫面"),
         (Path("a b.png"), "ChatGPT 畫面"))
    c.eq("沒有說明", m.parse_image_arg("shot.png"), (Path("shot.png"), ""))
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "Shot.PNG"
        p.write_bytes(PNG)
        uri = m.image_data_uri(p)
        c.true("副檔名大小寫不拘,轉成 data URI", uri.startswith("data:image/png;base64,"))
        c.eq("內容可還原", base64.b64decode(uri.split(",", 1)[1]), PNG)
        j = Path(tmp) / "a.jpg"
        j.write_bytes(b"x")
        c.true("jpg 是 image/jpeg", m.image_data_uri(j).startswith("data:image/jpeg;base64,"))
        g = Path(tmp) / "a.gif"
        g.write_bytes(b"x")
        try:
            m.image_data_uri(g)
            c.eq("gif 不支援要報錯", "沒有報錯", "ValueError")
        except ValueError:
            c.eq("gif 不支援要報錯", "ValueError", "ValueError")


def run_cli(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(TARGET), *args], capture_output=True,
                          text=True, encoding="utf-8")


def check_cli(c: Checker) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        src = t / "aeo-visibility-mybrand.tw-20261214.json"
        src.write_text(json.dumps(make_doc(), ensure_ascii=False), encoding="utf-8")
        shot = t / "chatgpt.png"
        shot.write_bytes(PNG)
        p = run_cli(str(src))
        want = t / "aeo-visibility-mybrand.tw-20261214.summary.html"
        c.eq("預設輸出:退出碼 0", p.returncode, 0)
        c.true("預設輸出檔名是 .summary.html", want.exists())
        c.eq("印出輸出路徑", p.stdout.strip(), str(want.resolve()))
        out = t / "x.html"
        p = run_cli(str(src), "-o", str(out), "--name", "別名", "--image", f"{shot}::畫面",
                    "--cta", "自訂 CTA")
        html = out.read_text(encoding="utf-8")
        c.eq("指定輸出:退出碼 0", p.returncode, 0)
        c.true("--name 生效", "別名" in html)
        c.true("--image 嵌入", "data:image/png;base64," in html and "畫面" in html)
        c.true("--cta 生效", "自訂 CTA" in html)
        gif = t / "a.gif"
        gif.write_bytes(b"x")
        p = run_cli(str(src), "-o", str(t / "y.html"), "--image", str(gif))
        c.eq("不支援的圖檔:退出碼 2", p.returncode, 2)
        c.false("不支援的圖檔:不產出檔案", (t / "y.html").exists())
        p = run_cli(str(src), "--image", str(t / "missing.png"))
        c.eq("圖檔不存在:退出碼 2", p.returncode, 2)
        p = run_cli(str(t / "nope.json"))
        c.eq("量測結果不存在:退出碼 2", p.returncode, 2)
        p = run_cli(str(src), "-o", str(t / "no-such-dir" / "z.html"))
        c.eq("-o 的資料夾不存在:退出碼 2", p.returncode, 2)
        c.false("-o 的資料夾不存在:不噴 traceback", "Traceback" in p.stderr)
        for name, bad in (("list.json", [make_doc()]),
                          ("tech.json", {"tool": "aeo-technical-audit", "schema_version": 1})):
            f = t / name
            f.write_text(json.dumps(bad, ensure_ascii=False), encoding="utf-8")
            o = t / (name + ".html")
            p = run_cli(str(f), "-o", str(o))
            c.eq(f"{name} 不是可見度量測結果:退出碼 2", p.returncode, 2)
            c.false(f"{name} 不是可見度量測結果:不產出檔案", o.exists())
            c.false(f"{name} 不是可見度量測結果:不噴 traceback", "Traceback" in p.stderr)
        old = t / "old.json"
        old.write_text(json.dumps(old_format_doc(), ensure_ascii=False), encoding="utf-8")
        p = run_cli(str(old), "-o", str(t / "old.html"))
        c.eq("舊版格式照樣產出:退出碼 0", p.returncode, 0)
        c.true("舊版格式:提醒少了來源類別這一段", "沒有記錄來源類別" in p.stderr)
        p = run_cli(str(src), "-o", str(t / "new.html"))
        c.eq("新版格式不提醒", p.stderr, "")


def main() -> int:
    if not TARGET.exists():
        print(f"找不到 {TARGET.relative_to(ROOT)}")
        return 1
    m = load()
    c = Checker()
    check_summary_data(c, m)
    check_render(c, m)
    check_images(c, m)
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
