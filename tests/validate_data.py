#!/usr/bin/env python3
"""資料檔與 skill 定義的靜態驗證(僅用標準函式庫,不需網路)。

這裡檢查的都是「壞掉了不會當機、但會安靜產出錯誤結論」的東西。
最重要的一項是 bot 分類的內部一致性:把訓練型標成檢索型不會讓任何程式報錯,
但會讓工具建議客戶「開放 GPTBot 以提升 AI 可見度」——那是這個領域最容易
被行家一眼看穿的錯誤,必須由機器擋下來。
"""

from __future__ import annotations

import json
import re
import sys
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VALID_PURPOSES = {"retrieval", "training"}
VALID_IMPACTS = {"high", "medium", "low", "none"}
VALID_ROBOTS_TXT = {"may_ignore"}

# 不小心提交的金鑰。公開 repo 洩漏使用者或自己的 key 是不可逆的事故。
SECRET_PATTERNS = [
    (r"sk-[A-Za-z0-9]{20,}", "OpenAI 風格金鑰"),
    (r"pplx-[A-Za-z0-9]{20,}", "Perplexity 金鑰"),
    (r"AIza[A-Za-z0-9_\-]{30,}", "Google API 金鑰"),
    (r"sk-ant-[A-Za-z0-9_\-]{20,}", "Anthropic 金鑰"),
    (r"ghp_[A-Za-z0-9]{30,}", "GitHub token"),
]

errors: list[str] = []
warnings: list[str] = []


def err(msg: str) -> None:
    errors.append(msg)
    print(f"  FAIL  {msg}")


def warn(msg: str) -> None:
    warnings.append(msg)
    print(f"  WARN  {msg}")


def ok(msg: str) -> None:
    print(f"  PASS  {msg}")


def check_plugin() -> None:
    print("\n[1] plugin.json")
    p = ROOT / ".claude-plugin" / "plugin.json"
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except Exception as exc:
        err(f"plugin.json 無法解析: {exc}")
        return
    for field in ("name", "version", "description"):
        if not d.get(field):
            err(f"plugin.json 缺少 {field}")
    if not re.fullmatch(r"\d+\.\d+\.\d+", str(d.get("version", ""))):
        err(f"version 不是語意化版號: {d.get('version')!r}")
    if not errors:
        ok(f"{d['name']} v{d['version']}")

    # marketplace.json 少了的話,`claude plugin marketplace add` 會直接失敗,
    # 也就是整個工具裝不起來——但 plugin.json 本身完全正常,單看它看不出問題。
    mp = ROOT / ".claude-plugin" / "marketplace.json"
    if not mp.exists():
        err("缺少 .claude-plugin/marketplace.json,使用者無法安裝這個 plugin")
        return
    try:
        mkt = json.loads(mp.read_text(encoding="utf-8"))
    except Exception as exc:
        err(f"marketplace.json 無法解析: {exc}")
        return
    entries = mkt.get("plugins") or []
    if not any(e.get("name") == d.get("name") for e in entries):
        err(f"marketplace.json 的 plugins 沒有列出 {d.get('name')!r}")
    else:
        ok(f"marketplace {mkt.get('name')!r} 已列出 {d['name']}")


def check_bots() -> None:
    print("\n[2] ai-bots.json")
    p = ROOT / "skills" / "aeo-technical-audit" / "data" / "ai-bots.json"
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except Exception as exc:
        err(f"ai-bots.json 無法解析: {exc}")
        return

    try:
        reviewed = datetime.strptime(d["list_reviewed"], "%Y-%m-%d").date()
    except (KeyError, ValueError) as exc:
        err(f"list_reviewed 缺少或格式錯誤(需 YYYY-MM-DD): {exc}")
        return

    age = (date.today() - reviewed).days
    if age > 365:
        err(f"bot 清單已 {age} 天未複核。過期的分類會安靜產出錯誤結論,"
            f"請對照各家官方文件更新後修改 list_reviewed。")
    elif age > 90:
        warn(f"bot 清單已 {age} 天未複核(政策為每季一次)。")
    else:
        ok(f"清單複核日 {reviewed}({age} 天前)")

    seen: set[str] = set()
    fallbacks: dict[str, str] = {}
    n_retrieval = n_ignore = 0
    for b in d.get("bots", []):
        ua = b.get("ua", "<未命名>")
        for field in ("ua", "vendor", "purpose", "impact"):
            if field not in b:
                err(f"{ua}: 缺少欄位 {field}")
        if ua in seen:
            err(f"{ua}: User-Agent 重複")
        seen.add(ua)

        # 這兩個欄位會改變宣告層的判定。拼錯不會報錯,只會讓特例安靜地失效
        if "robots_txt" in b:
            if b["robots_txt"] not in VALID_ROBOTS_TXT:
                err(f"{ua}: robots_txt 必須是 {VALID_ROBOTS_TXT},實得 {b['robots_txt']!r}")
            n_ignore += 1
        if "robots_fallback" in b:
            fallbacks[ua] = b["robots_fallback"]

        purpose, impact = b.get("purpose"), b.get("impact")
        if purpose not in VALID_PURPOSES:
            err(f"{ua}: purpose 必須是 {VALID_PURPOSES},實得 {purpose!r}")
            continue
        if impact not in VALID_IMPACTS:
            err(f"{ua}: impact 必須是 {VALID_IMPACTS},實得 {impact!r}")
            continue

        # 分類的內部一致性。這是這個檔案唯一真正嚴重的錯誤類型。
        if purpose == "training" and impact != "none":
            err(f"{ua}: 訓練型 bot 的 impact 必須是 none"
                f"(擋掉訓練型不影響 AI 可見度),實得 {impact!r}")
        if purpose == "retrieval":
            n_retrieval += 1
            if impact == "none":
                err(f"{ua}: 檢索型 bot 的 impact 不能是 none"
                    f"(擋掉檢索型會直接影響 AI 可見度)")

    if n_retrieval == 0:
        err("清單裡沒有任何檢索型 bot,可見度判讀會失效")
    else:
        ok(f"{len(seen)} 個 bot,分類一致({n_retrieval} 檢索型 / "
           f"{len(seen) - n_retrieval} 訓練型)")

    bad = [ua for ua, fb in fallbacks.items() if fb == ua or fb not in seen]
    for ua in bad:
        err(f"{ua}: robots_fallback 必須是清單裡另一個 bot 的 ua,實得 {fallbacks[ua]!r}")
    if not bad:
        ok(f"robots.txt 特例:{n_ignore} 個可能不理會,{len(fallbacks)} 個沒點名時改照其他 bot 的規則")


def check_skills() -> None:
    print("\n[3] SKILL.md")
    for skill_dir in sorted((ROOT / "skills").iterdir()):
        if not skill_dir.is_dir():
            continue
        f = skill_dir / "SKILL.md"
        if not f.exists():
            err(f"{skill_dir.name}: 找不到 SKILL.md")
            continue
        text = f.read_text(encoding="utf-8")
        if not text.startswith("---"):
            err(f"{skill_dir.name}: 缺少 frontmatter")
            continue
        parts = text.split("---", 2)
        if len(parts) < 3:
            err(f"{skill_dir.name}: frontmatter 未正確關閉")
            continue
        fm, body = parts[1], parts[2]

        m_name = re.search(r"^name:\s*(.+)$", fm, re.M)
        m_desc = re.search(r"^description:\s*(.+)$", fm, re.M)
        if not m_name:
            err(f"{skill_dir.name}: frontmatter 缺少 name")
        elif m_name.group(1).strip() != skill_dir.name:
            err(f"{skill_dir.name}: name 與目錄名不符 "
                f"({m_name.group(1).strip()!r})")
        if not m_desc:
            err(f"{skill_dir.name}: frontmatter 缺少 description")
            continue

        desc = m_desc.group(1).strip()
        # description 是 skill 唯一的觸發依據。太短觸發不了,太長會稀釋訊號。
        if len(desc) < 50:
            err(f"{skill_dir.name}: description 過短({len(desc)} 字),"
                f"觸發率會很差")
        elif len(desc) > 1200:
            warn(f"{skill_dir.name}: description 偏長({len(desc)} 字)")
        if len(body.strip()) < 500:
            err(f"{skill_dir.name}: SKILL.md 內容過少")
        else:
            ok(f"{skill_dir.name}(description {len(desc)} 字,"
               f"內容 {len(body.splitlines())} 行)")


def check_evals() -> None:
    print("\n[4] 觸發率題組")
    # 只認 eval-*.json。evals/ 底下還有別種 JSON(例如描述的歷史版本),
    # 用命名慣例區分比逐一排除清楚。
    files = sorted((ROOT / "evals").glob("eval-*.json"))
    if not files:
        err("evals/ 底下找不到任何 eval-*.json 題組")
        return
    for f in files:
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except Exception as exc:
            err(f"{f.name}: 無法解析 — {exc}")
            continue
        if not isinstance(d, list) or not d:
            err(f"{f.name}: 應為非空陣列")
            continue
        bad = [i for i, q in enumerate(d)
               if not isinstance(q, dict) or "query" not in q
               or not isinstance(q.get("should_trigger"), bool)]
        if bad:
            err(f"{f.name}: 第 {bad[:5]} 筆缺少 query 或 should_trigger")
            continue
        pos = sum(1 for q in d if q["should_trigger"])
        neg = len(d) - pos
        if pos == 0 or neg == 0:
            err(f"{f.name}: 正負案例必須都有(目前 {pos} 正 / {neg} 負)")
        else:
            ok(f"{f.name}:{len(d)} 題({pos} 正 / {neg} 負)")


def check_python() -> None:
    print("\n[5] Python 語法")
    import ast
    files = sorted(ROOT.rglob("*.py"))
    for f in files:
        try:
            ast.parse(f.read_text(encoding="utf-8"))
        except SyntaxError as exc:
            err(f"{f.relative_to(ROOT)}: {exc}")
    if not any(str(f) in e for e in errors for f in files):
        ok(f"{len(files)} 支腳本語法正確")


def check_secrets() -> None:
    print("\n[6] 金鑰外洩掃描")
    skip = {".git", "__pycache__", ".ci-out"}
    hits = 0
    for f in ROOT.rglob("*"):
        if not f.is_file() or any(s in f.parts for s in skip):
            continue
        if f.suffix.lower() in {".png", ".jpg", ".ico", ".woff", ".woff2"}:
            continue
        try:
            text = f.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for pattern, label in SECRET_PATTERNS:
            if re.search(pattern, text):
                err(f"{f.relative_to(ROOT)}: 疑似 {label}")
                hits += 1
    if hits == 0:
        ok("未發現疑似金鑰")


def main() -> int:
    check_plugin()
    check_bots()
    check_skills()
    check_evals()
    check_python()
    check_secrets()

    print(f"\n{'='*56}")
    if errors:
        print(f"失敗 {len(errors)} 項,警告 {len(warnings)} 項")
        return 1
    print(f"驗證通過" + (f"(警告 {len(warnings)} 項)" if warnings else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
