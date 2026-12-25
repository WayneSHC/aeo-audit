#!/usr/bin/env python3
"""Assemble the Apify Actor into a folder that can be pushed to Apify. Standard library only.

    python3 apify/build.py            # writes dist/apify/technical-audit/
    python3 apify/build.py -o DIR

Why a build step: the Actor reuses the skill's `audit.py`, `render_probe.py` and
`data/ai-bots.json`. Apify builds an Actor from one self-contained folder, and
keeping a second copy of those files in the repo would let the two drift. So the
repo holds one copy, and this script puts the Actor's own files and the shared
ones side by side.

Publishing is done by hand, from the output folder, with the Apify CLI
(`apify login`, then `apify push`). Two things have to be set in Apify Console,
because nothing in this folder can set them:

- Pricing model: pay per event, with two events whose names must match
  `src/actor_run.py` exactly: `page-audited` and `ai-crawler-check`. A run on the
  platform refuses to start when `page-audited` has no price, because an event the
  platform does not know is simply not charged. `ai-crawler-check` is not checked
  that way: left out, the live crawler requests are done at no charge.
- Leave the built-in per-dataset-item event unpriced. Rows for pages that could
  not be audited are written without a charge, and that event would charge them.
- Give the Actor a default run timeout that fits its largest input. A hundred
  sites with the live crawler requests on take several hours.

The listing steps, the text to paste into Console and the prices are in
`apify/listing.md`.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ACTOR = ROOT / "apify" / "technical-audit"
SKILL = ROOT / "skills" / "aeo-technical-audit"
DEFAULT_OUT = ROOT / "dist" / "apify" / "technical-audit"

# path in the built folder -> the single copy in the repo
SHARED = {
    "src/audit.py": SKILL / "scripts" / "audit.py",
    "src/render_probe.py": SKILL / "scripts" / "render_probe.py",
    "data/ai-bots.json": SKILL / "data" / "ai-bots.json",
    "LICENSE": ROOT / "LICENSE",
}
# Left behind by running the Actor locally, or by tools; never part of a build.
SKIP_DIRS = {"__pycache__", "storage", "apify_storage", "node_modules"}
# Hidden files and folders stay out: that is where a `.env` with an API token, an
# editor's settings or a `.git` folder would be. These are the only exceptions.
KEEP_HIDDEN = {".actor", ".dockerignore"}
SKIP_SUFFIXES = {".pyc", ".pyo"}


class BuildError(Exception):
    pass


def _own_files() -> dict[str, Path]:
    found: dict[str, Path] = {}
    for path in sorted(ACTOR.rglob("*")):
        rel = path.relative_to(ACTOR)
        if not path.is_file() or SKIP_DIRS.intersection(rel.parts):
            continue
        if any(part.startswith(".") and part not in KEEP_HIDDEN for part in rel.parts):
            continue
        if path.suffix in SKIP_SUFFIXES:
            continue
        found[rel.as_posix()] = path
    return found


def check_destination(out_dir: Path) -> None:
    """Refuse an output folder that holds, or sits inside, what the build reads.

    The output folder is emptied before each build. Pointing it at the sources
    would delete them.
    """
    out = Path(out_dir).resolve()
    for source in (ACTOR.resolve(), SKILL.resolve()):
        if out == source or source in out.parents or out in source.parents:
            raise BuildError(f"{out} overlaps the source folder {source}; "
                             "choose an output folder outside it.")


def _is_previous_build(out: Path) -> bool:
    try:
        spec = json.loads((out / ".actor" / "actor.json").read_text(encoding="utf-8"))
        ours = json.loads((ACTOR / ".actor" / "actor.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(spec, dict) and spec.get("name") == ours.get("name")


def build(out_dir: Path) -> list[str]:
    """Write the Actor to `out_dir` and return the files written, as sorted relative paths."""
    out = Path(out_dir)
    check_destination(out)
    if out.exists():
        if not out.is_dir():
            raise BuildError(f"{out} exists and is not a folder.")
        if any(out.iterdir()) and not _is_previous_build(out):
            raise BuildError(f"{out} is not empty and is not a previous build of this Actor; "
                             "refusing to replace it.")
        shutil.rmtree(out)

    plan = _own_files()
    for rel, source in SHARED.items():
        if rel in plan:
            raise BuildError(f"{rel} exists in {ACTOR} and would be replaced by the shared "
                             "copy. Remove one of them.")
        if not source.is_file():
            raise BuildError(f"Missing shared file: {source}")
        plan[rel] = source
    for rel in sorted(plan):
        target = out / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(plan[rel], target)
    return sorted(plan)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Assemble the Apify Actor folder.")
    ap.add_argument("-o", "--out", default=str(DEFAULT_OUT), help="output folder")
    args = ap.parse_args(argv)
    try:
        files = build(Path(args.out))
    except BuildError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"{len(files)} files written to {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
