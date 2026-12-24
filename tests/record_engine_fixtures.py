#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = ["httpx>=0.27"]
# ///
"""把各引擎的**真實回應**錄成 fixture。維護者用,不在 CI 跑。

為什麼需要這支:test_engines.py 原本的 fixture 是照官方文件的結構手寫的。
那能驗「照文件的格式送進來時解析得對」,但**驗不到文件與實作的落差**——
而 Gemini 轉址那個 bug 正是這一類:文件沒說 uri 是 vertexaisearch 包裝,
手寫 fixture 自然也不會有,於是測試全綠而量測結果全錯。

錄一次真的回應,格式落差就會現形,而且之後每次改解析都有真實資料護著。

用法(key 從環境變數讀,不接受命令列參數,避免留在 shell history):

    export PERPLEXITY_API_KEY=...
    uv run --script tests/record_engine_fixtures.py perplexity

    uv run --script tests/record_engine_fixtures.py --all   # 有 key 的全錄

輸出到 tests/fixtures/engines/<engine>.json。錄完會自動掃描疑似金鑰,
有疑慮就拒絕寫檔——這些檔案是要進版控的,外洩一次就永久留在歷史裡。
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

import httpx

HERE = Path(__file__).resolve().parent
OUT_DIR = HERE / "fixtures" / "engines"

# 固定的查詢。換題目等於換 fixture,舊的斷言可能就對不上了,
# 所以這裡寫死,不開放參數。要換請連同斷言一起改並說明原因。
QUERY = "What are the best open source web analytics tools?"

# 疑似金鑰的形狀。錄下來的回應理論上不含金鑰,但「理論上」不足以拿來
# 賭一個公開 repo 的提交歷史,所以寫檔前一律掃過。
SECRET_PATTERNS = [
    re.compile(r"sk-[A-Za-z0-9_\-]{20,}"),
    re.compile(r"pplx-[A-Za-z0-9]{20,}"),
    re.compile(r"AIza[A-Za-z0-9_\-]{30,}"),
    re.compile(r"gh[pousr]_[A-Za-z0-9]{30,}"),
    re.compile(r"Bearer\s+[A-Za-z0-9._\-]{20,}"),
]


def scan_for_secrets(text: str) -> list[str]:
    hits = []
    for pat in SECRET_PATTERNS:
        for m in pat.findall(text):
            # 只回報前綴,不要把疑似金鑰整串印到終端機上
            hits.append(f"{pat.pattern} → {m[:8]}…")
    return hits


def record_perplexity(key: str) -> dict:
    r = httpx.post(
        "https://api.perplexity.ai/chat/completions",
        headers={"Authorization": f"Bearer {key}"},
        json={"model": "sonar", "messages": [{"role": "user", "content": QUERY}]},
        timeout=90,
    )
    r.raise_for_status()
    return r.json()


def record_openai(key: str) -> dict:
    r = httpx.post(
        "https://api.openai.com/v1/responses",
        headers={"Authorization": f"Bearer {key}"},
        json={"model": "gpt-6-luna", "input": QUERY,
              "tools": [{"type": "web_search"}]},
        timeout=120,
    )
    r.raise_for_status()
    return r.json()


def record_gemini(key: str) -> dict:
    r = httpx.post(
        "https://generativelanguage.googleapis.com/v1beta/models/"
        "gemini-3.5-flash-lite:generateContent",
        headers={"x-goog-api-key": key},
        json={"contents": [{"parts": [{"text": QUERY}]}],
              "tools": [{"google_search": {}}]},
        timeout=120,
    )
    r.raise_for_status()
    return r.json()


ENGINES = {
    "perplexity": ("PERPLEXITY_API_KEY", record_perplexity),
    "openai": ("OPENAI_API_KEY", record_openai),
    "gemini": ("GEMINI_API_KEY", record_gemini),
}


def record(name: str) -> bool:
    env, fn = ENGINES[name]
    key = os.environ.get(env)
    if not key:
        print(f"  {name}: 跳過,{env} 未設定")
        return False

    print(f"  {name}: 呼叫中…", flush=True)
    try:
        payload = fn(key)
    except httpx.HTTPStatusError as exc:
        # 錯誤內容可能含請求細節,只印狀態碼
        print(f"  {name}: 失敗 HTTP {exc.response.status_code}")
        return False
    except httpx.HTTPError as exc:
        print(f"  {name}: 失敗 {type(exc).__name__}")
        return False

    text = json.dumps(payload, ensure_ascii=False, indent=2)
    leaks = scan_for_secrets(text)
    if leaks:
        print(f"  {name}: **回應含疑似金鑰,拒絕寫檔**")
        for h in leaks:
            print(f"      {h}")
        return False

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / f"{name}.json"
    out.write_text(text + "\n", encoding="utf-8")
    print(f"  {name}: 已寫入 {out.relative_to(HERE.parent)} ({len(text):,} bytes)")
    return True


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("-")]
    names = list(ENGINES) if "--all" in sys.argv else args
    if not names:
        print(__doc__)
        return 2
    bad = [n for n in names if n not in ENGINES]
    if bad:
        print(f"未知的引擎:{bad}。可用:{list(ENGINES)}")
        return 2

    print(f"查詢:{QUERY}\n")
    done = [n for n in names if record(n)]
    print(f"\n錄成 {len(done)}/{len(names)} 個。")
    if done:
        print("請人工看過一遍再提交——這些檔案會進公開版控。")
    return 0 if done else 1


if __name__ == "__main__":
    sys.exit(main())
