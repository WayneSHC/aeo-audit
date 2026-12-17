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
from urllib.parse import urlsplit

NO_RENDERER = ("The rendered comparison is not available in this environment "
               "(Playwright is not installed).")
NO_FILTER = ("The outbound connection filter could not be started, so the page was "
             "not rendered.")
LEFT_PUBLIC = ("The page sent the browser to a non-public address, so the rendered "
               "result was discarded.")
NOT_LOADED = "The page could not be loaded in the browser."
EXIT_NO_BROWSER = 2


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
    """`proxy`, when given, is an `egress_proxy.EgressProxy`: the browser's traffic
    all goes through it, and it refuses anything that is not a public address."""

    def __init__(self, render_command: list[str] | None, *, proxy=None) -> None:
        self._command = list(render_command) if render_command else None
        self._proxy = proxy

    def run_render_probe(self, url: str, timeout: float) -> dict:
        if not self._command:
            return {"available": False, "reason": NO_RENDERER}
        cmd = [*self._command, url, "--timeout", str(timeout)]
        if self._proxy is not None:
            try:
                cmd += ["--proxy", self._proxy.start()]
            except OSError:
                # Rendering without the filter would be the unsafe way to carry on.
                return {"available": False, "reason": NO_FILTER}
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
        if self._proxy is not None:
            # A refused navigation leaves the browser on the proxy's error page.
            # Comparing that with the static HTML would report a render gap that
            # is not there, so the whole result goes.
            landed = urlsplit(str(data.get("final_url") or url)).hostname or ""
            if self._proxy.was_blocked(landed):
                return {"available": False, "reason": LEFT_PUBLIC}
        final = str(data.get("final_url") or "")
        if final and urlsplit(final).scheme not in ("http", "https"):
            # The browser ended on its own error page or a blank one, not on a web
            # page. Reported as measured, that would read as "the page is empty".
            asked = urlsplit(url).hostname or ""
            refused = self._proxy is not None and self._proxy.was_blocked(asked)
            return {"available": False, "reason": LEFT_PUBLIC if refused else NOT_LOADED}
        status = data.get("status")
        if isinstance(status, int) and not isinstance(status, bool) and status >= 400:
            # An error page or a bot challenge is not the page; comparing it with the
            # HTML would report a render gap that says nothing about the site.
            return {"available": False,
                    "reason": f"The browser received HTTP {status} for this page, so there "
                              "was no rendered version to compare."}
        return {"available": True, **data}

    def fetch_crux(self, url: str, api_key: str | None, timeout: float) -> dict:
        return {"available": False,
                "reason": "Core Web Vitals are not part of this Actor."}
