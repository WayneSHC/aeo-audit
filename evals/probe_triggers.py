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
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path.home() / "code" / "aeo-audit"
BLOCKED = ["Bash", "WebFetch", "WebSearch", "Read", "Write", "Edit", "Glob", "Grep", "Task"]
TIMEOUT = 180


def _parse_stream(stdout: str) -> tuple[list[str], str]:
    """從 stream-json 抽出 skill 名稱,以及 result 訊息(失敗時的真正原因在這裡)。"""
    found: list[str] = []
    result_msg = ""
    for line in stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            d = json.loads(line)
        except json.JSONDecodeError:
            continue
        if d.get("type") == "result":
            result_msg = str(d.get("result") or "")[:200]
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
    return found, result_msg


def skills_invoked(query: str, attempts: int = 3) -> tuple[list[str], str]:
    """回傳 (被呼叫的 skill 名稱清單, 診斷訊息)。

    診斷不是 "ok" 時,**這一筆不能拿來計分**。失敗的 run 一定回傳空清單,
    而空清單和「正確地沒有觸發」長得一模一樣——把它當成負面案例答對,
    會讓負面正確率憑空變高。這是本腳本第一版真的犯過的錯。

    併發呼叫會撞到暫時性錯誤,所以重試。單次失敗不代表不觸發。
    """
    cmd = ["claude", "-p", query, "--output-format", "stream-json", "--verbose",
           "--disallowedTools", *BLOCKED]
    diag = "unknown"
    for n in range(attempts):
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=TIMEOUT)
        except subprocess.TimeoutExpired:
            diag = "TIMEOUT"
            continue
        found, result_msg = _parse_stream(p.stdout)
        if p.returncode == 0:
            return found, "ok"
        diag = f"EXIT{p.returncode}: {result_msg or (p.stderr or '')[:200]}"
        time.sleep(3 * (n + 1))
    return [], diag


def run(path: Path, expected: str) -> dict:
    cases = json.loads(path.read_text(encoding="utf-8"))
    results = []

    def one(i_case):
        i, case = i_case
        got, diag = skills_invoked(case["query"])
        return {"i": i, "query": case["query"], "should": case["should_trigger"],
                "got": got, "diag": diag}

    with ThreadPoolExecutor(max_workers=2) as ex:
        for r in ex.map(one, enumerate(cases)):
            results.append(r)
            if r["diag"] != "ok":
                mark = "ERR "
            else:
                hit = expected in r["got"]
                mark = "OK  " if (hit if r["should"] else not hit) else "MISS"
            got = ",".join(r["got"]) or "(無)"
            print(f"{mark} 期望={'觸發' if r['should'] else '不觸發'} "
                  f"實際={got} | {r['query'][:44]}", flush=True)
    return {"expected": expected, "results": sorted(results, key=lambda r: r["i"])}


def report(name: str, block: dict) -> None:
    exp = block["expected"]
    rs = block["results"]
    errs = [r for r in rs if r["diag"] != "ok"]
    # 只有成功執行的 run 能計分。失敗的一律排除,不能當成「沒觸發」。
    usable = [r for r in rs if r["diag"] == "ok"]
    pos = [r for r in usable if r["should"]]
    neg = [r for r in usable if not r["should"]]
    tp = sum(1 for r in pos if exp in r["got"])
    fp = sum(1 for r in neg if exp in r["got"])
    print(f"\n== {name} ==")
    if errs:
        print(f"  **執行失敗 {len(errs)}/{len(rs)} 筆,已排除不計分**")
        for e in errs[:3]:
            print(f"     {e['diag'][:90]}")
        if len(rs) - len(errs) < len(rs) * 0.8:
            print("     失敗比例過高,以下數字樣本不足,不要拿來下結論。")
    if pos:
        print(f"  正面(應觸發)  {tp}/{len(pos)}   recall  {tp/len(pos):.0%}")
    if neg:
        print(f"  負面(不應觸發) {len(neg)-fp}/{len(neg)}   誤觸發 {fp} 次")
    if tp + fp:
        print(f"  precision {tp/(tp+fp):.0%}")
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
