#!/usr/bin/env python3
"""Agensi 套件組裝的測試(僅用標準函式庫;第 [3] 段需要 uv)。

守四件事:
1. 驗證規則本身會擋東西:放一個 GitHub 連結或 subprocess 進去,組裝必須失敗。
   沒有被證明會失敗的檢查,等於沒有檢查。
2. 套件結構符合 Agensi 規則:單一頂層資料夾、根目錄 SKILL.md、frontmatter、
   只放文字檔、組裝結果可重現。
3. 組裝進去的腳本**單獨一支**也能跑。Agensi 把每支腳本放進暫存檔執行,
   讀不到套件裡的其他檔案,所以這裡把腳本單獨複製到空目錄去跑,
   而不是在 repo 裡跑——在 repo 裡跑永遠找得到 data/,測不出問題。
4. 方法論只有一份實作:套件裡的腳本和 repo 裡的是同一份,只差嵌入的資料;
   references 只差 markdown 連結轉成純文字。

第 [3] 段會起本地 fixture 伺服器(沿用 test_audit.py 的),需要能綁定本機埠。
"""

from __future__ import annotations

import ast
import hashlib
import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
BUILD = ROOT / "agensi" / "build.py"
TECH = ROOT / "skills" / "aeo-technical-audit"
VIS = ROOT / "skills" / "aeo-visibility-check"

EXPECTED = {
    "ai-crawler-block-finder": {
        "SKILL.md", "scripts/audit.py", "scripts/build_report.py",
        "references/methodology.md", "references/ai-bots.md", "references/remediation.md",
    },
    "ai-answer-sov-sampler": {
        "SKILL.md", "scripts/compute_sov.py", "references/query-design.md",
    },
}


def load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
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
            print(f"  PASS  {label}")
        else:
            self.failed.append(f"{label}\n      得到 {got!r}\n      期望 {want!r}")
            print(f"  FAIL  {label}: 得到 {got!r},期望 {want!r}")

    def true(self, label: str, got) -> None:
        self.eq(label, bool(got), True)

    def false(self, label: str, got) -> None:
        self.eq(label, bool(got), False)


def without_embedded(source: str) -> str:
    tree = ast.parse(source)
    tree.body = [n for n in tree.body if not (
        isinstance(n, ast.Assign)
        and any(getattr(t, "id", None) == "EMBEDDED_BOTS" for t in n.targets))]
    return ast.dump(tree)


def check_rules(c: Checker, b) -> None:
    print("\n[1] 驗證規則會擋東西")
    c.true("GitHub 連結被擋", b.check_links("Source: https://github.com/someone/repo"))
    c.true("沒有 scheme 的 GitHub 位址也被擋", b.check_links("see github.com/someone/repo"))
    c.true("任意外部網站被擋", b.check_links("Buy the full version at https://shop.test/x"))
    c.false("schema.org(JSON-LD 規格的一部分)放行",
            b.check_links('"@context": "https://schema.org"'))
    c.false("RFC 2606 示範網域放行", b.check_links("https://www.example.com/#organization"))
    c.false("sameAs 範例的佔位網址放行",
            b.check_links('"https://www.linkedin.com/company/..."'))

    good = "---\nname: demo-skill\ndescription: Does a thing. Use when asked.\n---\n\n# Demo\n"
    c.eq("合格的 SKILL.md 沒有錯誤", b.check_skill_md(good, "demo-skill"), [])
    c.true("沒有 frontmatter 被擋", b.check_skill_md("# Demo\n", "demo-skill"))
    c.true("name 與資料夾不一致被擋", b.check_skill_md(good, "other-skill"))
    c.true("name 含大寫被擋",
           b.check_skill_md(good.replace("demo-skill", "Demo-Skill"), "Demo-Skill"))
    c.true("缺 description 被擋",
           b.check_skill_md("---\nname: demo-skill\n---\n\n# Demo\n", "demo-skill"))
    c.true("description 超過 1024 字元被擋",
           b.check_skill_md(good.replace("Does a thing.", "x" * 1100), "demo-skill"))
    c.true("description 含角括號被擋",
           b.check_skill_md(good.replace("Does a thing.", "Does <b>a</b> thing."), "demo-skill"))

    logic = "def f():\n    return 1\n"
    table = "SOURCE_CATEGORY_DOMAINS = {'forum': ('ptt.cc',) * 500}\n"
    labels = "SOURCE_CATEGORY_LABELS = {'forum': '論壇' * 500}\n"
    c.eq("來源分類表是嵌入的資料,不算進腳本邏輯大小",
         b.logic_bytes(table + labels + logic), b.logic_bytes(logic))
    c.true("分類表以外的大型常數照算",
           b.logic_bytes("OTHER = ('x',) * 500\n" + logic) > b.logic_bytes(logic) and
           b.logic_bytes("OTHER = " + repr(("ptt.cc",) * 500) + "\n" + logic)
           > b.logic_bytes(logic))

    bots = {"list_reviewed": "2026-01-01", "bots": [{"ua": "X", "purpose": "retrieval"}]}
    src = "import json\nEMBEDDED_BOTS = None  # marker\n\ndef f():\n    return EMBEDDED_BOTS\n"
    out = b.embed_bots(src, bots)
    node = next(n for n in ast.parse(out).body if isinstance(n, ast.Assign))
    c.eq("嵌入後的字面值等於原始資料", ast.literal_eval(node.value), bots)
    for label, bad in [("找不到標記時拒絕", "import json\n"),
                       ("標記重複時拒絕", "EMBEDDED_BOTS = None\nEMBEDDED_BOTS = None\n")]:
        try:
            b.embed_bots(bad, bots)
            c.true(label, False)
        except b.BuildError:
            c.true(label, True)

    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        skill = tmp / "SKILL.md"
        skill.write_text(good.replace("# Demo", "# Demo\n\nMore at https://github.com/x/y"),
                         encoding="utf-8")
        script = tmp / "tool.py"
        script.write_text("print('hi')\n", encoding="utf-8")
        listing = {"demo-skill": {"title": "Demo", "skill_md": skill,
                                  "files": {"scripts/tool.py": script}}}
        errors = b.build_all(tmp / "out", listing)
        c.true("SKILL.md 有外連時組裝失敗", any("github" in e.lower() for e in errors))
        c.false("組裝失敗時不產出 ZIP", list((tmp / "out").glob("*.zip")))

        skill.write_text(good, encoding="utf-8")
        script.write_text("import subprocess\nsubprocess.run(['ls'])\n", encoding="utf-8")
        errors = b.build_all(tmp / "out", listing)
        c.true("腳本執行外部程式時組裝失敗", any("subprocess" in e for e in errors))

        script.write_text("import os\nkey = os.environ.get('X_API_KEY')\n", encoding="utf-8")
        errors = b.build_all(tmp / "out", listing)
        c.true("腳本讀環境變數時組裝失敗", any("environ" in e for e in errors))

        # references/ 與 plugin 版共用,plugin 版保留官方文件網址方便複核。
        # 組裝時只留連結文字;其他寫法的網址照樣擋,SKILL.md 與腳本裡的連結也不轉。
        script.write_text("print('hi')\n", encoding="utf-8")
        ref = tmp / "sources.md"
        ref.write_text("Sources: [OpenAI crawlers](https://developers.openai.com/api/docs/bots).\n",
                       encoding="utf-8")
        listing["demo-skill"]["files"]["references/sources.md"] = ref
        errors = b.build_all(tmp / "out", listing)
        c.eq("references 的 markdown 連結不會讓組裝失敗", errors, [])
        built = tmp / "out" / "demo-skill" / "references" / "sources.md"
        c.eq("套件裡的 references 只留連結文字",
             built.read_text(encoding="utf-8") if built.exists() else None,
             "Sources: OpenAI crawlers.\n")

        ref.write_text("Sources: https://developers.openai.com/api/docs/bots\n", encoding="utf-8")
        errors = b.build_all(tmp / "out", listing)
        c.true("references 的裸網址照樣擋下", any("developers.openai.com" in e for e in errors))

        ref.write_text("Sources: none.\n", encoding="utf-8")
        skill.write_text(good.replace("# Demo", "# Demo\n\n[Full version](https://shop.test/x)"),
                         encoding="utf-8")
        errors = b.build_all(tmp / "out", listing)
        c.true("SKILL.md 的 markdown 連結不轉,照樣擋下", any("shop.test" in e for e in errors))

    c.eq("連結文字保留、網址拿掉",
         b.strip_links("見 [OpenAI 文件](https://developers.openai.com/api/docs/bots)。"),
         "見 OpenAI 文件。")
    c.true("圖片連結不轉,照樣擋下", b.check_links(b.strip_links("![logo](https://cdn.test/a.png)")))
    c.true("<網址> 寫法不轉,照樣擋下", b.check_links(b.strip_links("<https://shop.test/x>")))


def run_build(out: Path) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(BUILD), "--out", str(out)],
                          capture_output=True, text=True, timeout=120)


def check_packages(c: Checker, b, out: Path, out2: Path) -> None:
    print("\n[2] 套件結構")
    p = run_build(out)
    c.eq("組裝成功", p.returncode, 0)
    if p.returncode != 0:
        print(p.stdout[-3000:], p.stderr[-3000:])
        return
    c.eq("組裝可重現(兩次輸出逐位元相同)", True, run_build(out2).returncode == 0 and all(
        hashlib.sha256((out / f"{s}.zip").read_bytes()).digest()
        == hashlib.sha256((out2 / f"{s}.zip").read_bytes()).digest() for s in EXPECTED))

    for slug, files in EXPECTED.items():
        zpath = out / f"{slug}.zip"
        c.true(f"{slug}: ZIP 存在", zpath.exists())
        if not zpath.exists():
            continue
        with zipfile.ZipFile(zpath) as z:
            names = [n for n in z.namelist() if not n.endswith("/")]
            c.true(f"{slug}: 所有檔案都在單一頂層資料夾 {slug}/",
                   all(n.startswith(f"{slug}/") for n in names))
            c.eq(f"{slug}: 檔案清單正確", {n[len(slug) + 1:] for n in names}, files)
            c.eq(f"{slug}: ZIP 完整性", z.testzip(), None)
            for n in names:
                try:
                    z.read(n).decode("utf-8")
                except UnicodeDecodeError:
                    c.true(f"{slug}: {n} 是 UTF-8 文字檔", False)

    audit_built = (out / "ai-crawler-block-finder" / "scripts" / "audit.py").read_text(encoding="utf-8")
    audit_repo = (TECH / "scripts" / "audit.py").read_text(encoding="utf-8")
    bots = json.loads((TECH / "data" / "ai-bots.json").read_text(encoding="utf-8"))
    node = next(n for n in ast.parse(audit_built).body if isinstance(n, ast.Assign)
                and any(getattr(t, "id", None) == "EMBEDDED_BOTS" for t in n.targets))
    c.eq("audit.py 嵌入的 bot 清單等於 data/ai-bots.json", ast.literal_eval(node.value), bots)
    c.eq("audit.py 除了嵌入的資料之外與 repo 版完全相同",
         without_embedded(audit_built), without_embedded(audit_repo))
    c.eq("compute_sov.py 與 repo 版逐位元相同",
         (out / "ai-answer-sov-sampler" / "scripts" / "compute_sov.py").read_bytes(),
         (VIS / "scripts" / "compute_sov.py").read_bytes())
    for slug, spec in b.LISTINGS.items():
        for rel, src in spec["files"].items():
            if rel.startswith("references/"):
                c.eq(f"{slug}: {rel} 與 repo 版只差連結轉成純文字",
                     (out / slug / rel).read_text(encoding="utf-8"),
                     b.strip_links(Path(src).read_text(encoding="utf-8")))


def check_standalone(c: Checker, out: Path) -> None:
    print("\n[3] 腳本單獨執行(模擬 Agensi 的暫存檔執行方式)")
    start_server = load("test_audit", HERE / "test_audit.py").start_server
    srv, base = start_server()
    try:
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            alone = tmp / "alone"
            alone.mkdir()
            script = alone / "audit.py"
            shutil.copy(out / "ai-crawler-block-finder" / "scripts" / "audit.py", script)
            result = tmp / "audit.json"
            p = subprocess.run(["uv", "run", "--script", str(script), f"{base}/index.html",
                                "-o", str(result), "--confirm", "1"],
                               capture_output=True, text=True, timeout=300, cwd=alone)
            c.eq("audit.py 單獨執行成功", p.returncode, 0)
            if p.returncode != 0:
                print(p.stderr[-3000:])
                return
            d = json.loads(result.read_text(encoding="utf-8"))
            bots = json.loads((TECH / "data" / "ai-bots.json").read_text(encoding="utf-8"))
            bot = {b["ua"]: b for b in d["bots"]}
            c.eq("用的是嵌入的 bot 清單", d["bot_list_reviewed"], bots["list_reviewed"])
            c.eq("宣告層判讀正常", bot["PerplexityBot"]["declared_allowed"], False)
            c.eq("差別待遇偵測正常", bot["Perplexity-User"]["live"]["blocked"], True)
            c.true("嵌入的資料帶著 robots_txt 欄位(可能不理會的 bot 照樣實測)",
                   bot["ChatGPT-User"]["live"].get("samples"))
            c.eq("嵌入的資料帶著 robots_fallback 欄位(Applebot 照 Googlebot 規則)",
                 bot["Applebot"].get("declared_via"), "Googlebot")
            c.eq("靜態主內容量測正常", d["static_content"]["state"], "ok")
            c.eq("沒有選配模組時渲染比對標為未量測", d["render_gap"]["measured"], False)
            c.true("渲染比對寫明是選配模組不在",
                   "audit_extras.py" in d["render_gap"].get("reason", ""))
            c.eq("沒有選配模組時 CWV 標為不可用", d["core_web_vitals"]["available"], False)
            c.true("CWV 寫明是選配模組不在",
                   "audit_extras.py" in d["core_web_vitals"].get("reason", ""))

            alone2 = tmp / "alone2"
            alone2.mkdir()
            report_script = alone2 / "build_report.py"
            shutil.copy(out / "ai-crawler-block-finder" / "scripts" / "build_report.py",
                        report_script)
            html_out = tmp / "report.html"
            p = subprocess.run([sys.executable, "-I", str(report_script), str(result),
                                str(html_out)], capture_output=True, text=True, timeout=120,
                               cwd=alone2)
            c.eq("build_report.py 單獨執行成功", p.returncode, 0)
            c.true("報告非空", html_out.exists() and html_out.stat().st_size > 3000)

            alone3 = tmp / "alone3"
            alone3.mkdir()
            sov = alone3 / "compute_sov.py"
            shutil.copy(out / "ai-answer-sov-sampler" / "scripts" / "compute_sov.py", sov)
            resp = tmp / "responses.jsonl"
            resp.write_text(json.dumps({
                "query": "q", "engine": "perplexity",
                "response": {"answer": "Example is good.",
                             "citations": ["https://www.example.com/a"]}}) + "\n",
                encoding="utf-8")
            sov_out = tmp / "sov.json"
            p = subprocess.run([sys.executable, "-I", str(sov), "score", str(resp),
                                "--brand-domain", "example.com", "--brand-names", "Example",
                                "-o", str(sov_out)], capture_output=True, text=True,
                               timeout=60, cwd=alone3)
            c.eq("compute_sov.py 單獨執行成功", p.returncode, 0)
            if p.returncode == 0:
                s = json.loads(sov_out.read_text(encoding="utf-8"))
                c.eq("單獨執行算出的引用率",
                     s["results"][0]["engines"]["perplexity"]["summary"]["citation_rate"], 1.0)
    finally:
        srv.shutdown()


def main() -> int:
    c = Checker()
    b = load("agensi_build", BUILD)
    check_rules(c, b)
    with tempfile.TemporaryDirectory() as tmp:
        out, out2 = Path(tmp) / "a", Path(tmp) / "b"
        check_packages(c, b, out, out2)
        if (out / "ai-crawler-block-finder.zip").exists():
            check_standalone(c, out)

    print(f"\n{'=' * 56}")
    if c.failed:
        print(f"失敗 {len(c.failed)} 項 / 通過 {c.passed} 項\n")
        for f in c.failed:
            print(f"  - {f}")
        return 1
    print(f"全部通過({c.passed} 項)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
