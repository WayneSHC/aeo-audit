#!/usr/bin/env python3
"""兩輪重現性檢查:同一對象連跑兩輪,量尺穩不穩(純標準函式庫,無相依)。

用法: compare_runs.py <第一輪.json> <第二輪.json> [--out 結果.json]

這不是趨勢比較。兩輪用同一份題組、同一組參數、相隔不超過 24 小時,
目的是在拿數字對外講話之前,先確認同一把尺量兩次會得到相近的結果。

容忍範圍是事先登錄的(見 SKILL.md「兩輪重現性」),不能看了結果再調:
  - 每個引擎把所有題目合併比較。逐格比不可行:每格只有 3 次,
    提及機率 0.5 時兩輪同一格差 2 次以上的機率約 22%,會把雜訊判成不穩定。
  - 指標是提及率與引用率,用兩比例 z 檢定。k 個共同引擎就是 2k 項檢定,
    門檻用 Bonferroni 校正,讓整體誤判率維持 5%:每項雙尾顯著水準 0.05/2k。
    不校正的話每項 5%,3 個引擎 6 項全過的機率只有 0.95^6 ≈ 74%,
    穩定的量尺每四次就有一次被判不穩,和逐格比的問題一樣大。
  - z 與門檻都取到小數第三位再比,印出來的數字就是判定用的數字。
  - 相隔時間用實際秒數判定,顯示時無條件進位到 0.1 小時,超過 24 小時不會印成 24.0。

次數一律用 compute_sov.summarize() 對每格樣本重算,不讀存檔裡的摘要:
方法論只有一份實作,舊版沒有次數欄位的結果也能比。

退出碼:0 在範圍內;1 超出範圍或有引擎無法判定;2 輸入錯誤或兩輪不可比較。
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import NormalDist

# 直接執行或測試以檔案路徑載入時,都要找得到同目錄的 compute_sov。
sys.path.insert(0, str(Path(__file__).resolve().parent))
from compute_sov import summarize  # noqa: E402

FAMILY_ALPHA = 0.05
MAX_GAP_HOURS = 24
METRICS = {"mention": "mentioned_samples", "citation": "cited_samples"}
METRIC_LABELS = {"mention": "提及率", "citation": "引用率"}
# compute_sov.summarize() 對每筆沒有 error 的樣本直接讀這三個欄位。
SAMPLE_KEYS = ("brand_mentioned", "brand_cited", "cited_domains")


def check_measurement(doc) -> None:
    """不是可見度量測結果就報 ValueError,不讓後面在半路崩潰或產出空白的結果。"""
    if not isinstance(doc, dict):
        raise ValueError("內容不是 JSON 物件")
    tool = doc.get("tool")
    if tool not in (None, "aeo-visibility-check"):
        raise ValueError(f"這是 {tool} 的結果，不是可見度量測")
    results = doc.get("results")
    if not isinstance(results, list) or not results:
        raise ValueError("沒有任何題目的量測結果")
    for row in results:
        engines = row.get("engines") if isinstance(row, dict) else None
        if not isinstance(engines, dict):
            raise ValueError("格式不對：每一題都要有 engines")
        for cell in engines.values():
            samples = cell.get("samples") if isinstance(cell, dict) else None
            if not isinstance(samples, list) or not all(
                    isinstance(s, dict) and ("error" in s or all(k in s for k in SAMPLE_KEYS))
                    for s in samples):
                raise ValueError("格式不對：樣本缺少必要欄位")


def load_measurement(path: Path) -> dict:
    """讀一份可見度量測結果。讀不到時報 OSError,內容不對時報 ValueError。"""
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise ValueError(f"{path.name} 不是合法的 JSON：{exc}") from None
    try:
        check_measurement(doc)
    except ValueError as exc:
        raise ValueError(f"{path.name} 不是可見度量測結果：{exc}") from None
    return doc


def engine_totals(doc: dict) -> dict[str, dict]:
    """每個引擎把所有題目合併後的可用樣本數、提及次數、引用次數。引擎名排序。"""
    totals: dict[str, dict] = {}
    for row in doc.get("results", []):
        for engine, cell in row.get("engines", {}).items():
            s = summarize(cell.get("samples", []))
            t = totals.setdefault(engine, {"usable_samples": 0, "mentioned_samples": 0,
                                           "cited_samples": 0})
            for key in t:
                t[key] += s.get(key, 0)
    return {e: totals[e] for e in sorted(totals)}


def z_limit(tests: int) -> float:
    """整體誤判率 FAMILY_ALPHA 下,每項檢定的 |z| 門檻(Bonferroni,雙尾)。"""
    return NormalDist().inv_cdf(1 - FAMILY_ALPHA / tests / 2)


def two_proportion_z(k1: int, n1: int, k2: int, n2: int) -> float:
    """兩比例 z 檢定的 |z|,用合併比例估標準誤。兩輪比例都是 0 或都是 1 時為 0。"""
    if n1 <= 0 or n2 <= 0:
        raise ValueError("分母必須大於 0")
    p = (k1 + k2) / (n1 + n2)
    if p in (0.0, 1.0):
        return 0.0
    se = math.sqrt(p * (1 - p) * (1 / n1 + 1 / n2))
    return abs(k1 / n1 - k2 / n2) / se


def parse_time(value) -> datetime | None:
    """ISO 8601 時間;沒有時區的當成 UTC。缺漏或讀不懂回傳 None。"""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        t = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def _queries(doc: dict) -> list[str]:
    return [str(r.get("query", "")) for r in doc.get("results", [])]


def _brands(doc: dict) -> list[str]:
    return sorted(doc.get("brand_domains") or [doc.get("brand_domain", "")])


def _names(doc: dict) -> list[str]:
    # 比對提及時不分大小寫(compute_sov.score_answer),這裡也一樣。
    return sorted({str(n).strip().lower() for n in doc.get("brand_names") or []})


def _reasons(a: dict, b: dict) -> tuple[list[str], float | None]:
    reasons = []
    if a.get("measured_at") == b.get("measured_at") and a.get("results") == b.get("results"):
        # 同一天的預設檔名相同,第二輪會蓋掉第一輪;拿同一份比自己一定「通過」。
        reasons.append("兩份是同一輪的結果")
    if _brands(a) != _brands(b):
        reasons.append("兩輪的品牌網域不同")
    if _names(a) != _names(b):
        reasons.append("兩輪的品牌名稱不同")
    if _queries(a) != _queries(b):
        reasons.append("兩輪的題組不同")
    na, nb = a.get("samples_per_query_per_engine"), b.get("samples_per_query_per_engine")
    if na != nb:
        reasons.append(f"兩輪的每格採樣次數不同（{na} 對 {nb}）")
    ta, tb = parse_time(a.get("measured_at")), parse_time(b.get("measured_at"))
    gap = None
    if ta is None or tb is None:
        reasons.append("量測時間缺漏或無法解讀")
    else:
        delta = abs(tb - ta)
        gap = -(-delta // timedelta(minutes=6)) / 10   # 無條件進位到 0.1 小時
        if delta > timedelta(hours=MAX_GAP_HOURS):
            reasons.append(f"兩輪相隔 {gap} 小時，超過 {MAX_GAP_HOURS} 小時")
    return reasons, gap


def _metric(ta: dict, tb: dict, key: str, limit: float) -> dict:
    ka, na, kb, nb = ta[key], ta["usable_samples"], tb[key], tb["usable_samples"]
    if na == 0 or nb == 0:
        return {"a": [ka, na], "b": [kb, nb], "z": None, "within": None}
    z = round(two_proportion_z(ka, na, kb, nb), 3)
    return {"a": [ka, na], "b": [kb, nb], "z": z, "within": z <= round(limit, 3)}


def compare(doc_a: dict, doc_b: dict) -> dict:
    reasons, gap = _reasons(doc_a, doc_b)
    tot_a, tot_b = engine_totals(doc_a), engine_totals(doc_b)
    only = sorted(set(tot_a) ^ set(tot_b))
    common = sorted(set(tot_a) & set(tot_b)) if not reasons else []
    tests = len(common) * len(METRICS)
    limit = z_limit(tests) if tests else None
    engines = {e: {name: _metric(tot_a[e], tot_b[e], key, limit) for name, key in METRICS.items()}
               for e in common}
    reproducible = (not reasons and bool(engines)
                    and all(m["within"] is True for e in engines.values() for m in e.values()))
    return {
        "comparable": not reasons,
        "reasons": reasons,
        "gap_hours": gap,
        "tests": tests,
        "z_limit": round(limit, 3) if limit else None,
        "engines_only_in_one": only,
        "engines": engines,
        "reproducible": reproducible,
    }


def _verdict(m: dict) -> str:
    if m["within"] is None:
        return "無法判定（有一輪沒有可用樣本）"
    return "在範圍內" if m["within"] else "超出範圍"


def _report(r: dict) -> str:
    lines = []
    if not r["comparable"]:
        lines.append("兩輪不可比較，不做判定：")
        lines += [f"  - {x}" for x in r["reasons"]]
        return "\n".join(lines)
    lines.append(f"兩輪相隔 {r['gap_hours']} 小時。")
    if r["tests"]:
        lines.append(f"門檻：z ≤ {r['z_limit']}（{r['tests']} 項檢定，整體誤判率 "
                     f"{FAMILY_ALPHA:.0%}）。")
    for e, ms in r["engines"].items():
        for name, m in ms.items():
            (ka, na), (kb, nb) = m["a"], m["b"]
            z = "—" if m["z"] is None else f"{m['z']:.3f}"
            lines.append(f"{e:11} {METRIC_LABELS[name]}  第一輪 {ka}/{na}  第二輪 {kb}/{nb}  "
                         f"z={z}  {_verdict(m)}")
    if r["engines_only_in_one"]:
        lines.append("只在一輪出現、沒有比較的引擎：" + "、".join(r["engines_only_in_one"]))
    if not r["engines"]:
        lines.append("兩輪沒有共同的引擎，無法判定。")
    lines.append("結論：" + ("兩輪在範圍內，量尺可重現。" if r["reproducible"]
                            else "兩輪沒有全部落在範圍內，先不要拿這組數字對外。"))
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="兩輪重現性檢查")
    ap.add_argument("first")
    ap.add_argument("second")
    ap.add_argument("--out", help="另外把判定結果寫成 JSON")
    try:
        args = ap.parse_args(argv)
    except SystemExit:
        return 2
    try:
        a = load_measurement(Path(args.first))
        b = load_measurement(Path(args.second))
    except OSError as exc:
        print(f"error: 讀不到量測結果：{exc}", file=sys.stderr)
        return 2
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    r = compare(a, b)
    print(_report(r))
    if args.out:
        try:
            Path(args.out).write_text(json.dumps(r, ensure_ascii=False, indent=2),
                                      encoding="utf-8")
        except OSError as exc:
            print(f"error: 寫不出 --out：{exc}", file=sys.stderr)
            return 2
    if not r["comparable"]:
        return 2
    return 0 if r["reproducible"] else 1


if __name__ == "__main__":
    sys.exit(main())
