#!/usr/bin/env python3
"""真實安裝下的 skill 觸發率量測。

不用 skill-creator 的 run_loop——那個把 skill 包成 slash command 來測,
量到的是「模型會不會主動叫 slash command」,和實際安裝後的行為差一個數量級。

這裡直接跑 claude -p,從 stream-json 抽出實際被呼叫的 skill 名稱。
會動到網路或檔案的工具全部關掉:我們量的是「有沒有決定要用這個 skill」,
不是「跑完一次稽核」。
"""
from __future__ import annotations

import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path.home() / "code" / "aeo-audit"
BLOCKED = ["Bash", "WebFetch", "WebSearch", "Read", "Write", "Edit", "Glob", "Grep", "Task"]
TIMEOUT = 180


def skills_invoked(query: str) -> tuple[list[str], str]:
    """回傳 (被呼叫的 skill 名稱清單, 診斷訊息)。"""
    cmd = ["claude", "-p", query, "--output-format", "stream-json", "--verbose",
           "--disallowedTools", *BLOCKED]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        return [], "TIMEOUT"
    if p.returncode != 0:
        return [], f"EXIT{p.returncode}: {(p.stderr or p.stdout or '')[:120]}"

    found: list[str] = []
    for line in p.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            d = json.loads(line)
        except json.JSONDecodeError:
            continue
        msg = d.get("message") or {}
        for b in msg.get("content") or []:
            if not isinstance(b, dict) or b.get("type") != "tool_use":
                continue
            if b.get("name") != "Skill":
                continue
            inp = b.get("input") or {}
            name = inp.get("skill") or inp.get("command") or "?"
            # plugin 安裝後名稱會帶命名空間,例如 aeo-audit:aeo-technical-audit
            found.append(name.split(":")[-1])
    return found, "ok"


def run(path: Path, expected: str) -> dict:
    cases = json.loads(path.read_text(encoding="utf-8"))
    results = []

    def one(i_case):
        i, case = i_case
        got, diag = skills_invoked(case["query"])
        return {"i": i, "query": case["query"], "should": case["should_trigger"],
                "got": got, "diag": diag}

    with ThreadPoolExecutor(max_workers=3) as ex:
        for r in ex.map(one, enumerate(cases)):
            results.append(r)
            hit = expected in r["got"]
            ok = hit if r["should"] else not hit
            mark = "OK  " if ok else "MISS"
            got = ",".join(r["got"]) or "(無)"
            print(f"{mark} 期望={'觸發' if r['should'] else '不觸發'} "
                  f"實際={got} | {r['query'][:44]}", flush=True)
    return {"expected": expected, "results": sorted(results, key=lambda r: r["i"])}


def report(name: str, block: dict) -> None:
    exp = block["expected"]
    rs = block["results"]
    pos = [r for r in rs if r["should"]]
    neg = [r for r in rs if not r["should"]]
    tp = sum(1 for r in pos if exp in r["got"])
    fp = sum(1 for r in neg if exp in r["got"])
    errs = [r for r in rs if r["diag"] != "ok"]
    print(f"\n== {name} ==")
    print(f"  正面(應觸發)  {tp}/{len(pos)}   recall  {tp/len(pos):.0%}")
    print(f"  負面(不應觸發) {len(neg)-fp}/{len(neg)}   誤觸發 {fp} 次")
    if tp + fp:
        print(f"  precision {tp/(tp+fp):.0%}")
    if errs:
        print(f"  執行異常 {len(errs)} 筆: {[e['diag'][:40] for e in errs][:3]}")
    for r in pos:
        if exp not in r["got"]:
            print(f"  漏觸發: {r['query'][:60]} → {','.join(r['got']) or '(無)'}")
    for r in neg:
        if exp in r["got"]:
            print(f"  誤觸發: {r['query'][:60]}")


def main() -> int:
    out = {}
    for fname, skill in [("eval-technical-audit.json", "aeo-technical-audit"),
                         ("eval-visibility-check.json", "aeo-visibility-check")]:
        print(f"\n--- {fname} ---", flush=True)
        out[skill] = run(ROOT / "evals" / fname, skill)
    print("\n" + "=" * 56)
    for skill, block in out.items():
        report(skill, block)
    Path("probe-result.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
