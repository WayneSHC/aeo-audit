#!/usr/bin/env python3
"""把 skills/ 裡的實作組裝成 Agensi 上架用的 ZIP(僅用標準函式庫,需要 Python 3.9+)。

為什麼組裝而不另存一份:方法論只能有一份實作。套件裡的腳本就是 repo 裡那一份,
組裝時只做兩件事:把 data/ai-bots.json 嵌進 audit.py(Agensi 會把每支腳本
單獨放進暫存檔執行,讀不到套件裡的其他檔案),以及把 references/ 裡的
markdown 連結轉成純文字(官方文件網址只留在 plugin 版)。

SKILL.md 例外:Agensi 版是英文,流程也不同(不用 API key,改用平台工具),
所以另寫在 agensi/<slug>/SKILL.md。判讀準則改了的話,兩邊都要改。

Agensi 規則(2026-12-05 查核)與這裡的對應檢查:
  單一頂層資料夾、根目錄有 SKILL.md、frontmatter 要有 name 與 description  → check_skill_md
  只交付文字檔;每個 listing 最多 200 個檔案、600 萬字元                  → check_package
  套件裡不得有平台外連結(GitHub、自己的網站、免費版、結帳頁)            → check_links
    (references/ 的 [文字](網址) 先轉成純文字,其他寫法照樣擋)            → strip_links
  不得在套件裡推銷其他產品(兩個 listing 不互相提及)                       → check_package
  腳本邏輯建議 20 KB 以內(不含註解、docstring、嵌入的資料)                → logic_bytes
  安全掃描會看「執行外部程式」與「讀取機密環境變數」                        → FORBIDDEN_CODE

有任何一項不過,整批都不產出,不會留下半套的 ZIP。

Usage:
  python3 agensi/build.py               # 輸出到 dist/agensi/
  python3 agensi/build.py --out DIR
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import pprint
import re
import shutil
import sys
import zipfile
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
AGENSI = ROOT / "agensi"
TECH = ROOT / "skills" / "aeo-technical-audit"
VIS = ROOT / "skills" / "aeo-visibility-check"
BOTS_JSON = TECH / "data" / "ai-bots.json"

LISTINGS = {
    "ai-crawler-block-finder": {
        "title": "AI Crawler Block Finder",
        "family": "aeo-technical-audit",
        "skill_md": AGENSI / "ai-crawler-block-finder" / "SKILL.md",
        "files": {
            "scripts/audit.py": TECH / "scripts" / "audit.py",
            "scripts/build_report.py": TECH / "scripts" / "build_report.py",
            "references/methodology.md": TECH / "references" / "methodology.md",
            "references/ai-bots.md": TECH / "references" / "ai-bots.md",
            "references/remediation.md": TECH / "references" / "remediation.md",
        },
        "embed_bots": "scripts/audit.py",
    },
    "ai-answer-sov-sampler": {
        "title": "AI Answer Share-of-Voice Sampler",
        "family": "aeo-visibility-check",
        "skill_md": AGENSI / "ai-answer-sov-sampler" / "SKILL.md",
        "files": {
            "scripts/compute_sov.py": VIS / "scripts" / "compute_sov.py",
            "references/query-design.md": VIS / "references" / "query-design.md",
        },
    },
}

MAX_FILES = 200
MAX_CHARS = 6_000_000
MAX_LOGIC_BYTES = 20 * 1024
TEXT_SUFFIXES = {".md", ".py", ".json", ".txt"}
MARKER = "EMBEDDED_BOTS = None"
# 固定時間戳:同樣的輸入組出逐位元相同的 ZIP,任何人都能重組比對。
ZIP_DATE = (1980, 1, 1, 0, 0, 0)

URL_RE = re.compile(r"https?://[^\s<>\"'`)\]]+", re.IGNORECASE)
# 允許的網址都不是推廣連結,而是規格或示範的一部分。
ALLOWED_HOSTS = {
    "schema.org",                                                    # JSON-LD 的 @context
    "example.com", "www.example.com", "example.org", "example.net",  # RFC 2606 保留的示範網域
}
# sameAs 範例的佔位網址:路徑以 ... 結尾,只示範格式,不指向任何實際頁面。
PLACEHOLDER_RE = re.compile(
    r"https://www\.(?:linkedin\.com|wikidata\.org|facebook\.com)/[\w/.-]*\.\.\.")
# 沒有 scheme 也要擋的位址。
FORBIDDEN_TERMS = ("github.com", "githubusercontent.com", "gitlab.com", "bitbucket.org")
# references/ 是 plugin 版與 Agensi 版共用的。plugin 版要留官方文件網址,複核清單時才點得到;
# Agensi 版不能有站外連結,所以組裝時只留連結文字。只轉 [文字](網址) 這一種寫法,
# 裸網址、<網址>、圖片、參考式連結都不轉,留給 check_links 擋下,不會悄悄放過。
MD_LINK_RE = re.compile(r"(?<!!)\[([^\]\n]+)\]\(https?://[^\s)]+\)", re.IGNORECASE)

# 套件裡的腳本一律不做這幾件事。需要的功能(渲染探測、CrUX)留在 plugin 版的
# audit_extras.py。純文字比對、連註解一起掃,比平台的掃描器更嚴,過得了這關才保險。
FORBIDDEN_CODE = [
    (re.compile(r"\bsubprocess\b"), "subprocess (runs external programs)"),
    (re.compile(r"\bos\.(?:system|popen|exec\w*|spawn\w*)\b"), "os.system/popen/exec (runs external programs)"),
    (re.compile(r"\bos\.environ\b|\bgetenv\b"), "os.environ/getenv (reads environment variables)"),
    (re.compile(r"(?<![\w.])(?:eval|exec)\s*\("), "eval/exec (runs dynamic code)"),
]

NAME_RE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")


class BuildError(Exception):
    pass


# --------------------------------------------------------------------------
# 組裝
# --------------------------------------------------------------------------

def _is_embedded(node: ast.stmt) -> bool:
    return isinstance(node, ast.Assign) and any(
        isinstance(t, ast.Name) and t.id == "EMBEDDED_BOTS" for t in node.targets)


# 寫在腳本裡的資料表。Agensi 的大小建議不含嵌入的資料,這些表和 EMBEDDED_BOTS 一樣不算進邏輯。
DATA_TABLES = {"EMBEDDED_BOTS", "SOURCE_CATEGORY_LABELS", "SOURCE_CATEGORY_DOMAINS"}


def _is_data_table(node: ast.stmt) -> bool:
    return isinstance(node, ast.Assign) and any(
        isinstance(t, ast.Name) and t.id in DATA_TABLES for t in node.targets)


def embed_bots(source: str, data: dict) -> str:
    """把 `EMBEDDED_BOTS = None` 那一行換成資料的 Python 字面值,並驗證換得正確。"""
    lines = source.splitlines(keepends=True)
    hits = [i for i, line in enumerate(lines) if line.startswith(MARKER)]
    if len(hits) != 1:
        raise BuildError(f"expected exactly one line starting with {MARKER!r}, found {len(hits)}")
    literal = pprint.pformat(data, width=100, sort_dicts=False)
    lines[hits[0]] = f"EMBEDDED_BOTS = {literal}  # 由 agensi/build.py 從 data/ai-bots.json 嵌入\n"
    out = "".join(lines)
    node = next(n for n in ast.parse(out).body if _is_embedded(n))
    if ast.literal_eval(node.value) != data:
        raise BuildError("embedded literal does not round-trip to the original data")
    return out


def strip_links(text: str) -> str:
    """把 [文字](網址) 換成「文字」。"""
    return MD_LINK_RE.sub(r"\1", text)


def assemble(spec: dict) -> dict[str, str]:
    try:
        files = {"SKILL.md": Path(spec["skill_md"]).read_text(encoding="utf-8")}
        for rel, src in spec["files"].items():
            text = Path(src).read_text(encoding="utf-8")
            files[rel] = strip_links(text) if rel.startswith("references/") else text
    except UnicodeDecodeError as exc:
        raise BuildError(f"not UTF-8 text: {exc}") from None
    if spec.get("embed_bots"):
        bots = json.loads(BOTS_JSON.read_text(encoding="utf-8"))
        files[spec["embed_bots"]] = embed_bots(files[spec["embed_bots"]], bots)
    return files


# --------------------------------------------------------------------------
# 檢查
# --------------------------------------------------------------------------

def check_links(text: str) -> list[str]:
    bad = []
    for m in URL_RE.finditer(text):
        url = m.group(0)
        if PLACEHOLDER_RE.fullmatch(url):
            continue
        host = (urlparse(url.rstrip(".,;:!?")).hostname or "").lower()
        if host not in ALLOWED_HOSTS:
            bad.append(url)
    lowered = text.lower()
    bad += [t for t in FORBIDDEN_TERMS if t in lowered]
    return bad


def check_skill_md(text: str, slug: str) -> list[str]:
    if not text.startswith("---\n"):
        return ["SKILL.md must start with YAML frontmatter (---)"]
    end = text.find("\n---\n", 4)
    if end < 0:
        return ["SKILL.md frontmatter is not closed with ---"]
    errors, fields = [], {}
    for line in text[4:end].splitlines():
        if not line.strip():
            continue
        key, sep, value = line.partition(":")
        value = value.strip()
        if not sep or line[:1].isspace():
            errors.append(f"frontmatter line is not a single-line 'key: value': {line[:60]!r}")
            continue
        quoted = len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'"
        if quoted:
            value = value[1:-1]
        elif ": " in value or " #" in value or value[:1] in "[]{}&*!|>%@`\"'":
            # YAML 會把這些字元當語法。平台用真正的 YAML 解析器讀,沒加引號就會壞。
            errors.append(f"frontmatter value for {key.strip()!r} needs quotes")
        fields[key.strip()] = value

    name, desc = fields.get("name", ""), fields.get("description", "")
    if not name:
        errors.append("frontmatter is missing 'name'")
    elif not NAME_RE.fullmatch(name) or len(name) > 64:
        errors.append(f"name {name!r} must be lowercase letters, digits and hyphens, 64 chars max")
    elif name != slug:
        errors.append(f"name {name!r} must match the package folder {slug!r}")
    if not desc:
        errors.append("frontmatter is missing 'description'")
    elif len(desc) > 1024:
        errors.append(f"description is {len(desc)} characters; the limit is 1024")
    if "<" in desc or ">" in desc:
        errors.append("description must not contain angle brackets")
    if not text[end + 5:].strip():
        errors.append("SKILL.md has no body after the frontmatter")
    return errors


def logic_bytes(source: str) -> int:
    """不含註解、docstring 與嵌入資料的程式碼大小。"""
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            body = node.body
            if (body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant)
                    and isinstance(body[0].value.value, str)):
                node.body = body[1:] or [ast.Pass()]
    tree.body = [n for n in tree.body if not _is_data_table(n)]
    return len(ast.unparse(tree).encode("utf-8"))


def check_package(slug: str, files: dict[str, str], others: list[str]) -> list[str]:
    errors = check_skill_md(files["SKILL.md"], slug)
    if len(files) > MAX_FILES:
        errors.append(f"{len(files)} files; the limit is {MAX_FILES}")
    total = sum(len(t) for t in files.values())
    if total > MAX_CHARS:
        errors.append(f"{total} characters; the limit is {MAX_CHARS}")
    for rel, text in sorted(files.items()):
        if Path(rel).suffix not in TEXT_SUFFIXES or rel.startswith(("/", ".")) or ".." in rel:
            errors.append(f"{rel}: only plain relative text files can ship")
        for bad in check_links(text):
            errors.append(f"{rel}: off-platform link or address {bad!r}")
        lowered = text.lower()
        for other in others:
            if other.lower() in lowered:
                errors.append(f"{rel}: mentions another listing ({other!r})")
        if rel.endswith(".py"):
            try:
                size = logic_bytes(text)
            except SyntaxError as exc:
                errors.append(f"{rel}: does not parse ({exc.msg}, line {exc.lineno})")
                continue
            if size > MAX_LOGIC_BYTES:
                errors.append(f"{rel}: {size} bytes of logic; the guideline is {MAX_LOGIC_BYTES}")
            for pattern, label in FORBIDDEN_CODE:
                if pattern.search(text):
                    errors.append(f"{rel}: uses {label}")
    return errors


# --------------------------------------------------------------------------
# 輸出
# --------------------------------------------------------------------------

def write_package(out_dir: Path, slug: str, files: dict[str, str]) -> Path:
    tree = out_dir / slug
    if tree.exists():
        shutil.rmtree(tree)
    for rel, text in files.items():
        path = tree / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))

    dirs = sorted({f"{slug}/"} | {f"{slug}/{p}/" for rel in files
                                  for p in [str(q) for q in Path(rel).parents if str(q) != "."]})
    zpath = out_dir / f"{slug}.zip"
    with zipfile.ZipFile(zpath, "w") as z:
        for d in dirs:
            info = zipfile.ZipInfo(d, date_time=ZIP_DATE)
            info.external_attr = (0o40755 << 16) | 0x10
            z.writestr(info, b"")
        for rel in sorted(files):
            info = zipfile.ZipInfo(f"{slug}/{rel}", date_time=ZIP_DATE)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            z.writestr(info, files[rel].encode("utf-8"))
    return zpath


def build_all(out_dir: Path, listings: dict | None = None) -> list[str]:
    """組裝並檢查全部 listing。回傳錯誤清單;有錯就一個 ZIP 都不寫。"""
    listings = LISTINGS if listings is None else listings
    errors: list[str] = []
    packages: dict[str, dict[str, str]] = {}
    for slug, spec in listings.items():
        try:
            files = assemble(spec)
        except (BuildError, OSError) as exc:
            errors.append(f"{slug}: {exc}")
            continue
        others = [x for s, o in listings.items() if s != slug
                  for x in (s, o.get("title"), o.get("family")) if x]
        errors += [f"{slug}: {e}" for e in check_package(slug, files, others)]
        packages[slug] = files
    if errors:
        return errors
    out_dir.mkdir(parents=True, exist_ok=True)
    for slug, files in packages.items():
        write_package(out_dir, slug, files)
    return []


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build the Agensi listing packages.")
    ap.add_argument("--out", default=str(ROOT / "dist" / "agensi"), help="output folder")
    args = ap.parse_args(argv)
    out = Path(args.out)

    errors = build_all(out)
    if errors:
        print("Build failed; no packages were written:", file=sys.stderr)
        for e in errors:
            print(f"  - {e}", file=sys.stderr)
        return 1

    for slug in LISTINGS:
        zpath = out / f"{slug}.zip"
        digest = hashlib.sha256(zpath.read_bytes()).hexdigest()
        with zipfile.ZipFile(zpath) as z:
            names = [n for n in z.namelist() if not n.endswith("/")]
            chars = sum(len(z.read(n).decode("utf-8")) for n in names)
        print(f"{zpath.name}: {len(names)} files, {chars:,} chars, sha256 {digest[:16]}")
        for n in names:
            if n.endswith(".py"):
                size = logic_bytes((out / n).read_text(encoding="utf-8"))
                print(f"  {n[len(slug) + 1:]}: {size:,} bytes of logic")
    return 0


if __name__ == "__main__":
    sys.exit(main())
