#!/usr/bin/env python3
"""組出 Gumroad 版的 aeo-audit 套件:dist/gumroad/aeo-audit-<版本>.zip。

內容取自目前 commit(git archive HEAD),不是工作區,所以 zip 一定對得上某個 commit。
外掛用到的路徑有未 commit 的改動時直接報錯,避免賣出去的版本和 GitHub 上的對不起來。
另外加進 gumroad/INSTALL.md(安裝說明)。

用法: python3 gumroad/build.py
"""
from __future__ import annotations

import io
import json
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PREFIX = "aeo-audit/"
# 外掛本體與授權。tests、evals、agensi 這些開發用的東西不放。
PATHS = [".claude-plugin", "skills", "README.md", "README.en.md", "LICENSE"]
INSTALL = ROOT / "gumroad" / "INSTALL.md"
FIXED_TIME = (1980, 1, 1, 0, 0, 0)


def git(*args: str) -> bytes:
    return subprocess.run(["git", *args], cwd=ROOT, check=True, capture_output=True).stdout


def main() -> int:
    dirty = git("status", "--porcelain", "--", *PATHS).decode().strip()
    if dirty:
        print("外掛的檔案有未 commit 的改動,先 commit 再組裝:\n" + dirty, file=sys.stderr)
        return 1
    if not INSTALL.is_file():
        print(f"找不到 {INSTALL}", file=sys.stderr)
        return 1

    version = json.loads(git("show", "HEAD:.claude-plugin/plugin.json"))["version"]
    commit = git("rev-parse", "--short", "HEAD").decode().strip()
    archive = git("archive", "--format=zip", "HEAD", *PATHS)

    out_dir = ROOT / "dist" / "gumroad"
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"aeo-audit-{version}.zip"

    with zipfile.ZipFile(io.BytesIO(archive)) as src:
        members = sorted((i for i in src.infolist() if not i.is_dir()), key=lambda i: i.filename)
        files = [(PREFIX + i.filename, src.read(i), i.external_attr) for i in members]
    files.append((PREFIX + "INSTALL.md", INSTALL.read_bytes(), 0o100644 << 16))

    names = [name for name, _, _ in files]
    if len(names) != len(set(names)):
        print("檔名重複,INSTALL.md 可能和外掛裡的檔案撞名", file=sys.stderr)
        return 1

    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data, attr in files:
            info = zipfile.ZipInfo(name, FIXED_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = attr or (0o100644 << 16)
            zf.writestr(info, data)

    print(f"{out.relative_to(ROOT)}: {len(files)} 個檔案,版本 {version},commit {commit}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
