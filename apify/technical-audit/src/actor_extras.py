"""The Actor's stand-in for the skill's `audit_extras.py`. Standard library only.

`audit.py` hands its two optional measurements to a helper object: the rendered
comparison and Core Web Vitals. The skill's helper starts the render probe with
`uv run --script` and reads a CrUX API key from the environment. Neither fits a
hosted Actor: the image installs Playwright into its own interpreter, and the
Actor takes no API keys. This module provides the same two methods with the same
return shapes, so `audit.py` runs unchanged.

Reasons are written in English, because they surface in the Actor's output.
"""

from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path

NO_RENDERER = ("The rendered comparison is not available in this environment "
               "(Playwright is not installed).")
EXIT_NO_BROWSER = 2
EXIT_LEFT_PUBLIC = 3


def find_render_command(script: Path) -> list[str] | None:
    """How to start the skill's render_probe.py here, or None if there is no way.

    Inside the Actor image Playwright is importable, so the current interpreter
    runs the script directly. From a checkout it usually is not, and the script
    is started the way the skill starts it, through uv.
    """
    if not script.exists():
        return None
    if importlib.util.find_spec("playwright") is not None:
        return [sys.executable, str(script)]
    uv = shutil.which("uv")
    return [uv, "run", "--script", str(script)] if uv else None


def _ascii_tail(text: str) -> str:
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    return lines[-1][:200] if lines and lines[-1].isascii() else ""


class Extras:
    def __init__(self, render_command: list[str] | None, *, public_only: bool = False,
                 allow_hosts=()) -> None:
        self._command = list(render_command) if render_command else None
        self._public_only = public_only
        self._allow_hosts = sorted(allow_hosts)

    def run_render_probe(self, url: str, timeout: float) -> dict:
        if not self._command:
            return {"available": False, "reason": NO_RENDERER}
        cmd = [*self._command, url, "--timeout", str(timeout)]
        if self._public_only:
            cmd.append("--public-only")
            for host in self._allow_hosts:
                cmd += ["--allow-host", host]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                                  errors="replace", timeout=timeout * 3 + 90)
        except subprocess.TimeoutExpired:
            return {"available": False, "reason": "The render probe timed out."}
        except OSError as exc:
            return {"available": False,
                    "reason": f"The render probe could not be started ({type(exc).__name__})."}
        if proc.returncode == EXIT_NO_BROWSER:
            return {"available": False,
                    "reason": "Chromium is not installed in this environment."}
        if proc.returncode == EXIT_LEFT_PUBLIC:
            return {"available": False,
                    "reason": "The page sent the browser to a non-public address, so the "
                              "rendered result was discarded."}
        if proc.returncode != 0:
            tail = _ascii_tail(proc.stderr)
            return {"available": False,
                    "reason": "The render probe exited with an error"
                              + (f": {tail}" if tail else ".")}
        try:
            data = json.loads(proc.stdout)
        except json.JSONDecodeError:
            return {"available": False,
                    "reason": "The render probe returned output that could not be read."}
        if not isinstance(data, dict):
            return {"available": False,
                    "reason": "The render probe returned output that could not be read."}
        return {"available": True, **data}

    def fetch_crux(self, url: str, api_key: str | None, timeout: float) -> dict:
        return {"available": False,
                "reason": "Core Web Vitals are not part of this Actor."}
